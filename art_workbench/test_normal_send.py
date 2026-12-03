"""Normal-send authorization, frozen models and read-only draft diagnostics."""
import json
from unittest.mock import patch
import unittest

from .agent_runtime import AgentRuntime
from .collaboration import Collaboration
from .connections import Connections
from .errors import WorkbenchError
from .plans import Plans
from .production import Production
from . import test_deepening_boundaries as boundaries
from .workspace import serialize


RECT = boundaries.RECT


class NormalSend(unittest.TestCase):
    setUp = boundaries.DeepeningBoundaries.setUp

    def config(self, name="first", kind="chat", **extra):
        return Connections(self.ws).save("normal-connection-" + name, {
            "name": name, "kind": kind, "model": name, "base_url": "http://127.0.0.1:9/v1", **extra,
        })

    def send(self, text, **extra):
        self.config()
        conv = self.collab.create("normal-conversation", self.a, "自然发送")["id"]
        sent = self.collab.send("normal-send", conv, {
            "text": text, "entry_action": "send", "refs": [
                {"version_id": self.base["id"], "purpose": "composition"},
                {"version_id": self.base["id"], "purpose": "material"},
            ], **extra,
        })
        return conv, sent

    def claim(self):
        return self.runtime.claim()

    def proposal(self, turn, text, **extra):
        return Plans(self.service).propose(turn, {
            "user_quote": text, "method": "local.crop@1", "base_version_id": self.base["id"], "params": RECT, **extra,
        }, "normal-proposal")

    def test_normal_question_exposes_read_tools_and_cannot_produce(self):
        text = "看这盏灯的构图，先只给意见"
        conv, sent = self.send(text)
        def transport(_, config, method, path, body, **kwargs):
            names = {t["name"] for t in body["tools"]}
            self.assertTrue({"list_methods", "read_method", "list_references"} <= names)
            self.assertNotIn("propose_plan", names)
            self.assertNotIn("submit_work", names)
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "先看轮廓与留白。"}]}]}
        with patch.object(Connections, "http", transport):
            self.runtime.run(self.claim())
        self.assertEqual(self.collab.read(conv)["turns"][0]["state"], "completed")
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 0)

    def test_lantern_crop_runs_once_from_normal_send_with_frozen_refs(self):
        text = "用这版提灯从左 20、上 20 开始裁切 393×761，给我候选"
        conv, sent = self.send(text)
        original = self.ws.read_blob(self.base["sha256"])
        def transport(_, config, method, path, body, **kwargs):
            self.assertIn("propose_plan", {t["name"] for t in body["tools"]})
            if any(item.get("type") == "function_call_output" for item in body["input"]):
                return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "裁切工作已登记。"}]}]}
            return {"output": [{"type": "function_call", "name": "propose_plan", "call_id": "plan-crop",
                    "arguments": serialize({"user_quote": text, "method": "local.crop@1", "base_version_id": self.base["id"],
                                            "params": RECT})}]}
        with patch.object(Connections, "http", transport):
            self.runtime.run(self.claim())
        with self.ws.transaction() as db:
            works = db.execute("SELECT * FROM work_orders").fetchall()
        self.assertEqual(len(works), 1)
        self.service.render_crop(self.service.claim_crop())
        work = self.service.work(works[0]["id"])
        self.assertEqual([r["purpose"] for r in work["refs"]], ["composition", "material"])
        self.assertEqual(self.ws.read_blob(self.base["sha256"]), original)
        from PIL import Image
        from io import BytesIO
        with Image.open(BytesIO(self.service.version_media(work["version_id"]))) as candidate:
            self.assertEqual(candidate.size, (393, 761))
        state = self.collab.read(conv)
        self.assertEqual(state["turns"][0]["plan"]["steps"][0]["work_id"], work["id"])
        repeated = self.collab.send("normal-send", conv, {"text": text, "entry_action": "send", "refs": [
            {"version_id": self.base["id"], "purpose": "composition"}, {"version_id": self.base["id"], "purpose": "material"}]})
        self.assertEqual(repeated, sent)

    def test_conflicting_or_unbound_scope_requires_exact_decision(self):
        text = "请裁切这盏灯，给我候选，保持完整"
        conv, _ = self.send(text)
        turn = self.claim()
        plan = self.proposal(turn, text)
        self.assertEqual(plan["state"], "needs_decision")
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 0)
        with self.assertRaises(WorkbenchError):
            Plans(self.service).decide("normal-stale-confirm", plan["id"], {
                "action": "confirm", "plan_rev": 1, "proposal_hash": "changed"})
        result = Plans(self.service).decide("normal-confirm", plan["id"], {
            "action": "confirm", "plan_rev": 1, "proposal_hash": plan["proposal_hash"]})
        self.assertIsNotNone(result["steps"][0]["work_id"])

    def test_conversation_revision_conflicts_and_disabled_does_not_inherit(self):
        first = self.config()
        second = self.config("second")
        conv = self.collab.create("normal-models-conversation", self.a, "模型选择")["id"]
        self.collab.set_settings("normal-project-models", self.a, {"settings_rev": 0,
            "choices": {"assistant": {"mode": "explicit", "connection_id": first["id"], "connection_rev": 1}}}, project_level=True)
        chosen = self.collab.set_settings("normal-models-v1", conv, {"settings_rev": 0, "choices": {
            "assistant": {"mode": "explicit", "connection_id": second["id"], "connection_rev": 1},
            "image": {"mode": "disabled"}}})
        sent = self.collab.send("normal-frozen-message", conv, {"text": "讨论灯光", "entry_action": "send", "settings_rev": 1})
        self.assertEqual(sent["models"]["assistant"]["connection_id"], second["id"])
        self.assertEqual(sent["models"]["image"]["state"], "disabled")
        with self.assertRaises(WorkbenchError) as exc:
            self.collab.set_settings("normal-models-stale", conv, {"settings_rev": 0, "choices": {}})
        self.assertEqual(exc.exception.code, "settings_changed")
        self.collab.set_settings("normal-models-v2", conv, {"settings_rev": 1, "choices": {"assistant": {"mode": "disabled"}}})
        self.assertEqual(self.claim()["connection_id"], second["id"])
        disabled = self.collab.send("normal-disabled-message", conv, {"text": "先保存我", "entry_action": "send"})
        self.assertEqual(disabled["state"], "blocked")
        self.assertEqual(self.collab.settings(conv)["resolved"]["assistant"]["state"], "disabled")
        with self.assertRaises(WorkbenchError) as exc:
            self.collab.send("normal-stale-settings-send", conv, {"text": "过期", "entry_action": "send", "settings_rev": 1})
        self.assertEqual(exc.exception.code, "settings_changed")

    def test_media_freezes_on_send_and_credential_change_does_not_rewrite_work(self):
        self.config("image-old", "image", api_key="old")
        text = "请生成一张蓝色的提灯图"
        conv, _ = self.send(text, refs=[])
        turn = self.claim()
        old = json.loads(turn["context"])["models"]["image"]
        new = self.config("image-new", "image", api_key="new", is_default=True)
        plan = self.proposal(turn, text, method="provider.generate@1", base_version_id=None, params={"prompt": "蓝色提灯"})
        work = plan["steps"][0]["work_id"]
        with self.ws.transaction() as db:
            row = db.execute("SELECT * FROM work_orders WHERE id=?", (work,)).fetchone()
            self.assertEqual(row["connection_id"], old["connection_id"])
            self.assertNotEqual(row["connection_id"], new["id"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests").fetchone()[0], 0)
        self.assertEqual(self.service.work(work)["state"], "waiting_approval")

    def test_draft_probe_does_not_persist_or_reuse_key_at_new_address(self):
        stored = self.config(api_key="ORIGINAL_CREDENTIAL")
        connections = Connections(self.ws)
        with self.ws.transaction() as db:
            before = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in
                      ("connections", "connection_versions", "connection_checks", "external_requests", "commands")}
        credentials = sorted((self.ws.root / "credentials").iterdir())
        seen = []
        def transport(conn, config, method, path, body=None, **kwargs):
            seen.append(kwargs.get("test_key") if kwargs.get("test_key") is not None else conn.secret(config))
            raise WorkbenchError(502, "provider_rejected", "external raw body", http_status=404)
        with patch.object(Connections, "http", transport):
            draft = {**stored, "api_key": "", "base_url": "http://127.0.0.1:9/v1"}
            result = connections.probe(draft)
            self.assertEqual(result["status"], "probe_unavailable")
            draft["base_url"] = "http://127.0.0.1:8/v1"
            connections.probe(draft)
            draft["api_key"] = "DRAFT_CREDENTIAL"
            connections.probe(draft)
        self.assertEqual(seen, ["ORIGINAL_CREDENTIAL", "", "DRAFT_CREDENTIAL"])
        self.assertNotIn("external raw body", serialize(result))
        self.assertEqual(credentials, sorted((self.ws.root / "credentials").iterdir()))
        with self.ws.transaction() as db:
            after = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in before}
        self.assertEqual(after, before)

    def test_video_probe_is_explicitly_unverified_and_never_calls_models(self):
        with patch.object(Connections, "http", side_effect=AssertionError("no probe supported")):
            result = Connections(self.ws).probe({"kind": "video", "name": "v", "model": "fixture",
                                                  "base_url": "http://127.0.0.1:9/v2"})
        self.assertEqual(result["status"], "probe_unavailable")

    def test_no_model_message_rebind_is_visible_and_keeps_original_id(self):
        conv = self.collab.create("normal-model-less-conv", self.a, "草稿")["id"]
        sent = self.collab.send("normal-model-less-send", conv, {"text": "先只给意见", "entry_action": "send"})
        self.assertEqual(sent["state"], "blocked")
        connection = self.config()
        rebound = self.collab.control("normal-model-less-resume", sent["turn_id"], "resume")
        self.assertTrue(rebound["bound"])
        self.assertEqual(rebound["connection_id"], connection["id"])
        self.assertEqual(self.collab.read(conv)["messages"][0]["id"], sent["message_id"])
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events WHERE kind='turn.model_bound'").fetchone()[0], 1)
