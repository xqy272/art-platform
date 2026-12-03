"""Isolated scope and model wire regressions with the frozen lantern input."""
from io import BytesIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from .agent_runtime import AgentRuntime
from .collaboration import Collaboration
from .connections import Connections
from .domain_http import read
from .errors import WorkbenchError
from .knowledge import publish_note, save_note
from .mcp_server import ArtTools
from .service import ArtService
from .test_collaboration import FIXTURE
from .workspace import Workspace, prepare_root, serialize, timestamp

RECT = {"x": 20, "y": 20, "width": 393, "height": 761}


def wire(*packets):
    return BytesIO(b"".join(b"data: " + (p if isinstance(p, bytes) else serialize(p).encode()) + b"\r\n\r\n"
                            for p in packets))


class DeepeningBoundaries(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ws = Workspace(prepare_root(Path(temp.name) / "art"))
        self.service = ArtService(self.ws)
        self.collab = Collaboration(self.service)
        self.runtime = AgentRuntime(self.service)
        self.addCleanup(self.runtime.pool.shutdown)
        self.a = self.service.create_project("boundary-project-a", "A")["id"]
        self.b = self.service.create_project("boundary-project-b", "B")["id"]
        self.base = self.service.import_png(self.a, "boundary-lantern", "lantern.png", FIXTURE.read_bytes())["version"]

    def test_v6_projects_keep_their_publications_through_web_agent_and_mcp(self):
        marker = "A_PRIVATE_COMPOSITION_NOTES"
        work = self.service.crop(self.a, "boundary-local-crop", self.base["id"], RECT)
        self.service.render_crop(self.service.claim_crop())
        note = save_note(self.service, "boundary-notes", work["id"], marker)
        publish_note(self.service, "boundary-publish", work["id"], note["rev"])
        delivery = self.service.deliver(self.a, "boundary-crop-delivery", self.service.work(work["id"])["version_id"])
        with self.ws.transaction(write=True) as db:
            db.execute("DROP TABLE refinement_previews")
            for table in ("work_consumptions", "work_waits", "steer_receipts"):
                db.execute(f"DROP TABLE {table}")
            db.execute("ALTER TABLE agent_steps DROP COLUMN assembly_id")
            for table in ("method_defaults", "method_packages", "knowledge_search", "conversation_summaries", "prompt_assemblies"):
                db.execute(f"DROP TABLE {table}")
            for table in ("art_plan_steps", "art_plans", "connection_checks", "conversation_settings", "project_model_settings"):
                db.execute(f"DROP TABLE {table}")
            db.execute("DROP INDEX method_project_publications")
            db.execute("ALTER TABLE method_publications DROP COLUMN project_id")
            db.execute("ALTER TABLE reference_items DROP COLUMN scope")
            db.execute("INSERT INTO method_publications VALUES(?,?,?,1,?)",
                       ("local.crop@1", note["rev"] + 1, serialize({**note, "project_id": self.b, "notes": "FORGED_PROJECT"}),
                        timestamp()))
            db.execute("INSERT INTO method_publications VALUES(?,?,?,1,?)",
                       ("local.crop@1", note["rev"] + 2, "not json", timestamp()))
            db.execute("PRAGMA user_version=6")
        self.service = ArtService(Workspace(self.ws.root))
        self.runtime = AgentRuntime(self.service)
        self.addCleanup(self.runtime.pool.shutdown)

        def api(path):
            out = []
            h = SimpleNamespace(path=path, server=SimpleNamespace(service=self.service),
                                send_json=lambda _, value: out.append(value))
            self.assertTrue(read(h, path))
            return out[0]

        for path in ("/api/v2/methods", f"/api/v2/projects/{self.b}/methods", f"/api/v2/projects/{self.b}/references"):
            self.assertNotIn(marker, serialize(api(path)))
            self.assertNotIn("FORGED_PROJECT", serialize(api(path)))
        self.assertIn(marker, serialize(api(f"/api/v2/projects/{self.a}/references")))
        for project, expected in ((self.a, True), (self.b, False)):
            result = self.runtime.dispatch({"context": serialize({"project_id": project})}, "read_method",
                                           {"method": "local.crop@1"}, "read-case")
            self.assertEqual(marker in serialize(result), expected)
            mcp = ArtTools(8876)
            with patch.object(mcp.client, "read", side_effect=api):
                mcp_result = mcp.execute("art_methods", {"project_id": project}, None)
            self.assertEqual(marker in serialize(mcp_result), expected)
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM method_publications WHERE project_id IS NULL").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests").fetchone()[0], 0)
        self.assertEqual(self.service.crop(self.a, "boundary-local-crop", self.base["id"], RECT), work)
        self.assertEqual(self.service.deliver(self.a, "boundary-crop-delivery", self.service.work(work["id"])["version_id"]),
                         delivery)

    def run_protocol(self, protocol, *, fault=None):
        Connections(self.ws).save(f"wire-{protocol}", {
            "kind": "chat", "name": protocol, "model": "fixture", "base_url": "http://127.0.0.1:9/v1",
            "protocol": protocol, "defaults": {"max_requests": 2, "stream": True},
        })
        conv = self.collab.create(f"conversation-{protocol}", self.a, protocol)["id"]
        specs = [{"version_id": self.base["id"], "purpose": "构图", "region": RECT},
                 {"version_id": self.base["id"], "purpose": "material", "priority": 95}]
        sent = self.collab.send(f"one-turn-{protocol}", conv, {"text": "裁切", "mode": "execute", "refs": specs})
        arguments = serialize({"method": "local.crop@1", "base_version_id": self.base["id"], "params": RECT})
        requests = []

        def transport(conn, config, method, path, body, on_event, **_):
            requests.append(body)
            if protocol == "responses":
                parts = body["input"][0]["content"]
                self.assertEqual([p["type"] for p in parts], ["input_text", "input_text", "input_image", "input_text", "input_image"])
            else:
                parts = body["messages"][1]["content"]
                self.assertEqual([p["type"] for p in parts], ["text", "text", "image_url", "text", "image_url"])
            self.assertIn("构图", parts[1]["text"])
            self.assertIn("region", parts[1]["text"])
            self.assertIn("材质", parts[3]["text"])
            if len(requests) > 1:
                if protocol == "responses":
                    self.assertEqual([x["call_id"] for x in body["input"] if x.get("type") == "function_call_output"], ["crop-1", "read-1"])
                    return {"id": "followup", "output": [{"type": "message", "content": [{"type": "output_text", "text": "已提交"}]}]}
                self.assertEqual([x["tool_call_id"] for x in body["messages"] if x["role"] == "tool"], ["crop-1", "read-1"])
                return {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "已提交"}}]}
            call_args = "{" if fault == "bad_arguments" else "{}"
            other_id = "crop-1" if fault == "duplicate_id" else "read-1"
            if protocol == "responses":
                data = [{"type": "response.output_item.added", "sequence_number": 1, "output_index": 0,
                         "item": {"type": "function_call", "id": "item-crop", "call_id": "crop-1", "name": "submit_work"}},
                        {"type": "response.function_call_arguments.delta", "sequence_number": 2, "output_index": 0,
                         "item_id": "item-crop", "delta": arguments}]
                if fault != "eof":
                    data.append({"type": "response.completed", "sequence_number": 1 if fault == "out_of_order" else 3,
                                 "response": {"status": "completed", "output": [
                                     {**data[0]["item"], "arguments": arguments},
                                     {"type": "function_call", "id": "item-read", "call_id": other_id,
                                      "name": "list_methods", "arguments": call_args}]}})
            else:
                def call(index, id_, name, args):
                    return {"index": index, "id": id_, "type": "function", "function": {"name": name, "arguments": args}}
                data = [{"id": "chat-wire", "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [
                    call(0, "crop-1", "submit_work", arguments), call(1, other_id, "list_methods", call_args)]}}]}]
                if fault != "eof":
                    data += [{"id": "chat-wire", "choices": [{"index": 0, "delta": {},
                              "finish_reason": "length" if fault == "length" else "tool_calls"}]}, b"[DONE]"]
            return conn._read_events(wire(*data), on_event, protocol)

        with patch.object(Connections, "http", transport):
            self.runtime.run(self.runtime.claim())
        result = self.collab.read(conv)
        sent_turn = next(t for t in result["turns"] if t["id"] == sent["turn_id"])
        self.assertEqual(sent_turn["state"], "interrupted" if fault else "completed", sent_turn)
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders WHERE origin_turn=?", (sent["turn_id"],)).fetchone()[0],
                             0 if fault else 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests WHERE turn_id=?", (sent["turn_id"],)).fetchone()[0],
                             1 if fault else 2)

    def test_responses_sends_purposes_and_runs_complete_tool_batch(self):
        self.run_protocol("responses")

    def test_chat_completions_sends_purposes_and_pairs_two_calls_in_one_chunk(self):
        self.run_protocol("chat_completions")

    def test_chat_length_writes_no_work(self):
        self.run_protocol("chat_completions", fault="length")

    def test_responses_out_of_order_writes_no_work(self):
        self.run_protocol("responses", fault="out_of_order")

    def test_chat_bad_second_call_writes_no_work(self):
        self.run_protocol("chat_completions", fault="bad_arguments")

    def test_responses_duplicate_call_id_writes_no_work(self):
        self.run_protocol("responses", fault="duplicate_id")

    def test_responses_eof_writes_no_work(self):
        self.run_protocol("responses", fault="eof")

    def test_ref_errors_have_no_side_effect(self):
        conv = self.collab.create("boundary-b-chat", self.b, "B")["id"]
        with self.assertRaises(WorkbenchError) as exc:
            self.collab.send("boundary-cross-ref", conv, {"text": "偷看", "refs": [{"version_id": self.base["id"], "purpose": "材质"}]})
        self.assertEqual(exc.exception.code, "version_not_found")
        self.assertEqual(self.collab.read(conv)["messages"], [])
