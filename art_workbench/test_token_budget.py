"""Regressions for the real false 32K block and resuming undispatched inputs."""
from copy import deepcopy
import json
from unittest.mock import patch
import unittest

from . import test_deepening_boundaries as boundaries
from .connections import Connections
from .errors import WorkbenchError
from .lifecycle import referenced_blobs
from .prompt_assembly import Assembly
from .token_budget import count_text, encoder, estimate
from .workspace import new_id, serialize, sha, timestamp


class TokenBudget(unittest.TestCase):
    setUp = boundaries.DeepeningBoundaries.setUp

    def connection(self, defaults=None, **extra):
        return Connections(self.ws).save(new_id("config"), {
            "kind": "chat", "name": "Context regression", "model": "user-model",
            "base_url": "http://127.0.0.1:9", "defaults": defaults or {}, **extra,
        })

    def send(self, text):
        conversation = self.collab.create(new_id("conversation"), self.a, "预算恢复")["id"]
        sent = self.collab.send(new_id("message"), conversation, {"text": text, "entry_action": "send"})
        return sent["turn_id"]

    def saved_turn(self, identifier):
        with self.ws.transaction() as db:
            return dict(db.execute("SELECT * FROM chat_turns WHERE id=?", (identifier,)).fetchone())

    @staticmethod
    def response(*args, **kwargs):
        return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "已核对原来的输入。"}]}]}

    def test_chinese_bpe_is_offline_and_counts_tokens_instead_of_bytes(self):
        encoder.cache_clear()
        with patch("socket.socket.connect", side_effect=AssertionError("token counts must be offline")):
            sample = "只修改这盏提灯，保留人物轮廓和材质。" * 1000
            measured = count_text(sample + "<|endoftext|>")
        self.assertLess(measured, len(sample.encode("utf-8")) // 2)
        self.assertGreater(measured, 1000)

    def test_unconfigured_window_has_no_32k_or_reply_cap_and_keeps_requirements(self):
        self.connection()
        text = "只讨论，不制作。" + "保留人物轮廓和灯光。" * 1800
        identifier = self.send(text)
        captured = []
        def transport(*args, **kwargs):
            captured.append(deepcopy(args[4]))
            return self.response()
        with patch.object(Connections, "http", transport):
            self.runtime.run(self.runtime.claim())
        self.assertEqual(self.saved_turn(identifier)["state"], "completed")
        self.assertEqual(len(captured), 1)
        self.assertIn(text, serialize(captured[0]))
        self.assertNotIn("max_output_tokens", captured[0])
        with self.ws.transaction() as db:
            row = db.execute("SELECT id FROM prompt_assemblies WHERE turn_id=?", (identifier,)).fetchone()
        budget = Assembly(self.service).inspect(row[0])["budget"]
        self.assertIsNone(budget["context_limit"])
        self.assertIsNone(budget["required_inputs_fit"])
        self.assertGreater(budget["text_bytes"], 32768)
        self.assertEqual(budget["output_reserved"], 0)

    def test_explicit_budget_edit_resumes_same_turn_without_rebinding_its_model(self):
        connection = self.connection({"context_tokens": 4096, "output_tokens": 1000})
        identifier = self.send("只给意见，保留每个条件：" + "保护灯光和轮廓" * 1000)
        with patch.object(Connections, "http", side_effect=AssertionError("must block before sending")):
            self.runtime.run(self.runtime.claim())
        before = self.saved_turn(identifier)
        self.assertEqual(json.loads(before["error"])["code"], "context_budget_exceeded")
        self.connection({"context_tokens": 131072, "output_tokens": 8192},
                        id=connection["id"], config_version=1)
        self.collab.control("budget-apply-settings-and-resume", identifier, "resume")
        captured = []
        def transport(*args, **kwargs):
            captured.append(deepcopy(args[4]))
            return self.response()
        with patch.object(Connections, "http", transport):
            self.runtime.run(self.runtime.claim())
        after = self.saved_turn(identifier)
        self.assertEqual(after["state"], "completed")
        self.assertEqual(after["message_id"], before["message_id"])
        self.assertEqual(after["connection_rev"], 1)
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["max_output_tokens"], 8192)
        with self.ws.transaction() as db:
            row = db.execute("SELECT id FROM prompt_assemblies WHERE turn_id=?", (identifier,)).fetchone()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests WHERE turn_id=?", (identifier,)).fetchone()[0], 1)
            history = db.execute("SELECT payload FROM events WHERE kind='prompt.reassembled'").fetchone()
            self.assertIsNotNone(history)
            old = json.loads(history[0])
            self.assertIn(old["previous_manifest_blob"], referenced_blobs(db))
            self.assertIn(old["previous_payload_blob"], referenced_blobs(db))
        budget = Assembly(self.service).inspect(row[0])["budget"]
        self.assertEqual(budget["context_limit"], 131072)
        self.assertEqual(budget["binding"]["connection_rev"], 2)

    def test_old_byte_block_is_rechecked_using_exact_original_payload(self):
        self.connection()
        identifier = self.send("先只讨论构图")
        payload = {"model": "user-model", "instructions": "用户原有保护条件", "input": [
            {"role": "user", "content": "原版本和范围必须保留。"}],
            "tools": [], "store": False, "stream": True}
        assembly_id = new_id("assembly")
        source = self.ws.put_blob(serialize(payload).encode())
        legacy = {"budget": {"context_limit": 32768, "estimated_units": 34621,
                             "required_inputs_fit": False, "omitted": []},
                  "stage": {"phase": "prepare"}, "outbound": {"status": "blocked", "payload_hash": sha(serialize(payload).encode())}}
        manifest = self.ws.put_blob(serialize(legacy).encode())
        with self.ws.transaction(write=True) as db:
            db.execute("INSERT INTO prompt_assemblies VALUES(?,?,?,?,?,?,?,?)",
                       (assembly_id, self.a, identifier, None, 0, manifest, source, timestamp()))
            db.execute("UPDATE chat_turns SET state='interrupted',error=? WHERE id=?",
                       (serialize({"code": "context_budget_exceeded", "message": "old byte limit"}), identifier))
        self.collab.control("legacy-budget-normal-resume", identifier, "resume")
        captured = []
        def transport(*args, **kwargs):
            captured.append(deepcopy(args[4]))
            return self.response()
        with patch.object(Connections, "http", transport):
            self.runtime.run(self.runtime.claim())
        self.assertEqual(captured, [payload])
        self.assertEqual(self.saved_turn(identifier)["state"], "completed")
        self.assertIsNone(Assembly(self.service).inspect(assembly_id)["budget"]["context_limit"])
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM prompt_assemblies WHERE turn_id=?", (identifier,)).fetchone()[0], 1)

    def test_prepared_payload_remains_immutable_and_chat_output_limit_matches_reserve(self):
        self.connection()
        identifier = self.send("只讨论")
        turn = self.runtime.claim()
        config = Connections(self.ws).selected("chat")
        config.update(protocol="chat_completions")
        config["defaults"] = {"context_tokens": 262144, "output_tokens": 16384}
        payload = {"model": "user-model", "messages": [{"role": "user", "content": "固定要求"}]}
        assembled, receipt = Assembly(self.service).record(turn, 0, config, payload, stage={})
        self.assertEqual(assembled["max_completion_tokens"], 16384)
        changed = {**payload, "messages": [{"role": "user", "content": "不能替换已经准备的要求"}]}
        again, same = Assembly(self.service).record(turn, 0, config, changed, stage={})
        self.assertEqual(again, assembled)
        self.assertEqual(same, receipt)

    def test_invalid_context_settings_are_rejected_at_save(self):
        for defaults in ({"context_tokens": True}, {"context_tokens": 0}, {"output_tokens": -1},
                         {"context_tokens": 4096, "output_tokens": 4096}):
            with self.subTest(defaults=defaults), self.assertRaises(WorkbenchError):
                self.connection(defaults)

    def test_unknown_window_still_reports_honest_estimates(self):
        budget = estimate('{"text":"没有配置上下文窗口"}', 1, {})
        self.assertEqual(budget["limit_source"], "unknown")
        self.assertIsNone(budget["required_inputs_fit"])
        self.assertEqual(budget["estimated_media_tokens"], 2048)

    def test_budget_resume_does_not_follow_a_changed_provider(self):
        connection = self.connection({"context_tokens": 4096, "output_tokens": 1000})
        identifier = self.send("只给意见：" + "保护灯光和轮廓" * 1000)
        with patch.object(Connections, "http", side_effect=AssertionError("must not call any provider")):
            self.runtime.run(self.runtime.claim())
            self.connection({"context_tokens": 131072}, id=connection["id"], config_version=1,
                            base_url="http://127.0.0.1:10")
            self.collab.control("changed-provider-budget-resume", identifier, "resume")
            self.runtime.run(self.runtime.claim())
        turn = self.saved_turn(identifier)
        self.assertEqual(turn["connection_rev"], 1)
        self.assertNotIn("budget_override", json.loads(turn["context"]))
        self.assertEqual(json.loads(turn["error"])["code"], "context_budget_exceeded")

    def test_an_external_request_blocks_reassembly_even_if_manifest_says_blocked(self):
        self.connection()
        identifier = self.send("只讨论")
        turn = self.runtime.claim()
        config = Connections(self.ws).selected("chat")
        payload = {"model": config["model"], "input": [{"role": "user", "content": "保持原请求"}]}
        assembly = Assembly(self.service)
        payload, receipt = assembly.record(turn, 0, config, payload, stage={})
        self.runtime.external(turn, config, payload)
        with self.ws.transaction(write=True) as db:
            row = db.execute("SELECT manifest_blob FROM prompt_assemblies WHERE id=?", (receipt,)).fetchone()
            manifest = json.loads(self.ws.read_blob(row[0]))
            manifest["outbound"]["status"] = "blocked"
            blob = self.ws.put_blob(serialize(manifest).encode())
            db.execute("UPDATE prompt_assemblies SET manifest_blob=? WHERE id=?", (blob, receipt))
        with self.assertRaises(WorkbenchError) as error:
            assembly.record(turn, 0, config, {"model": "different"}, stage={})
        self.assertEqual(error.exception.code, "assembly_already_dispatched")
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests WHERE turn_id=?", (identifier,)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT manifest_blob FROM prompt_assemblies WHERE id=?", (receipt,)).fetchone()[0], blob)
