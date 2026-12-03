from io import BytesIO
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from .agent_runtime import AgentRuntime
from .collaboration import Collaboration
from .connections import Connections
from .errors import WorkbenchError
from .production import Production
from .service import ArtService
from .workspace import APPLICATION_ID, DB_NAME, SCHEMA, SCHEMA_VERSION, Workspace, prepare_root

FIXTURE = Path(__file__).with_name("data") / "samples" / "lantern.png"


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ws = Workspace(prepare_root(Path(temp.name) / "workspace"))
        self.service = ArtService(self.ws)
        self.collab = Collaboration(self.service)
        self.connections = Connections(self.ws)
        self.project = self.service.create_project("test-project-create", "模型与返工")["id"]
        self.original = self.service.import_png(self.project, "test-image-import", "提灯.png", FIXTURE.read_bytes())
        self.version = self.original["version"]["id"]
        self.conn = self.connections.save("save-config-first", {
            "kind": "chat", "name": "本地测试", "model": "fixture", "base_url": "http://127.0.0.1:9/v1",
            "api_key": "private-test-key", "defaults": {"max_requests": 2},
        })

    def conversation(self):
        return self.collab.create("create-conversation-key", self.project, "局部返工")["id"]

    def test_connection_freezes_credentials_and_never_returns_key(self):
        updated = self.connections.save("save-config-second", {
            "id": self.conn["id"], "config_version": 1, "kind": "chat", "name": "另一模型",
            "model": "new-model", "base_url": "http://127.0.0.1:9/v2", "api_key": "next-private-key",
        })
        self.assertEqual(updated["config_version"], 2)
        first = self.connections.selected("chat", self.conn["id"], 1)
        self.assertEqual(self.connections.secret(first), "private-test-key")
        self.assertNotIn("private", json.dumps(self.connections.list()))
        self.assertEqual(self.connections.secret(self.connections.selected("chat")), "next-private-key")

    def test_explicit_refs_spec_versions_and_branch_scope_are_frozen(self):
        conv = self.conversation()
        self.collab.publish_spec("spec-publish-first", self.project, "保留金色和轮廓\n\t不能更改其他部位", 0)
        message = self.collab.send("send-fixed-context", conv, {
            "text": "先讨论灯光\n可以比较暖色和冷色", "parent_id": None, "mode": "discuss",
            "refs": [{"version_id": self.version, "purpose": "base"}],
        })
        self.collab.publish_spec("spec-publish-second", self.project, "第二份约定", 1)
        with self.ws.transaction() as db:
            turn = db.execute("SELECT * FROM chat_turns WHERE id=?", (message["turn_id"],)).fetchone()
        self.assertEqual(json.loads(turn["context"])["spec"]["rev"], 1)
        self.assertEqual(json.loads(turn["context"])["refs"][0]["version_id"], self.version)
        other_project = self.service.create_project("other-project-key", "另一个项目")["id"]
        other_conv = self.collab.create("other-conv-create", other_project, "私有")["id"]
        with self.assertRaises(WorkbenchError) as error:
            self.collab.send("invalid-cross-parent", other_conv, {
                "text": "使用另一个会话的消息", "parent_id": message["message_id"], "mode": "discuss", "refs": [],
            })
        self.assertEqual(error.exception.code, "message_scope_mismatch")
        self.assertEqual(self.collab.search(self.project, "灯光")["messages"][0]["id"], message["message_id"])

    def test_streaming_reply_persists_and_discussion_has_no_production_tools(self):
        conv = self.conversation()
        self.collab.send("stream-discuss-send", conv, {"text": "先谈风格", "parent_id": None, "mode": "discuss", "refs": []})
        runtime = AgentRuntime(self.service)
        self.addCleanup(runtime.pool.shutdown)
        turn = runtime.claim()
        def transport(_self, config, method, path, body, **kwargs):
            names = {t["name"] for t in body["tools"]}
            self.assertTrue({"list_methods", "read_method", "list_assets"} <= names)
            self.assertFalse(names & {"submit_work", "propose_plan", "propose_sequence", "review_result", "export_version"})
            on_event = kwargs["on_event"]
            on_event({"type": "response.created", "response": {"id": "provider-test-response"}})
            on_event({"type": "response.output_text.delta", "item_id": "text", "delta": "先确定金色的光。"})
            return {"id": "provider-test-response", "usage": {"output_tokens": 8},
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": "先确定金色的光。"}]}]}
        with patch.object(Connections, "http", transport):
            runtime.run(turn)
        result = self.collab.read(conv)
        self.assertEqual(result["turns"][0]["state"], "completed")
        self.assertEqual(result["messages"][-1]["text"], "先确定金色的光。")
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 0)
            receipt = db.execute("SELECT state,receipt FROM external_requests").fetchone()
        self.assertEqual(receipt["state"], "completed")
        self.assertEqual(json.loads(receipt["receipt"])["usage"]["output_tokens"], 8)

    def test_incomplete_tool_stream_cannot_execute(self):
        stream = BytesIO(b'data: {"type":"response.output_item.added","output_index":0,"item":'
                         b'{"id":"item-1","call_id":"call-1","type":"function_call","name":"submit_work"}}\n\n')
        with self.assertRaises(WorkbenchError) as error:
            Connections._read_events(stream, None)
        self.assertEqual(error.exception.code, "provider_incomplete")

    def test_model_image_approval_is_reserved_once_and_stop_releases_it(self):
        self.connections.save("image-config-key", {"kind": "image", "name": "图像", "model": "fixture",
                              "base_url": "http://127.0.0.1:9/v1", "api_key": "image-private"})
        production = Production(self.service)
        work = production.submit("image-propose-key", self.project, "provider.edit@1", self.version,
                                  {"prompt": "只改变灯光"}, [])
        body = {"action": "approve", "proposal_hash": work["proposal_hash"]}
        self.assertEqual(production.control("image-approve-key", work["id"], body)["state"], "queued")
        production.control("image-approve-key", work["id"], body)
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT reserved FROM project_limits").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests WHERE work_id=?", (work["id"],)).fetchone()[0], 1)
        production.control("image-stop-key", work["id"], {"action": "stop"})
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT reserved FROM project_limits").fetchone()[0], 0)
        self.assertIsNone(production.claim())

    def test_batch_adoption_is_atomic_and_method_batch_has_partial_errors(self):
        other = self.service.import_png(self.project, "test-second-asset", "第二盏.png", FIXTURE.read_bytes())
        self.service.adopt(other["asset_id"], "pre-adopt-another", other["version"]["id"], 0)
        items = [
            {"asset_id": self.original["asset_id"], "version_id": self.version, "expected_rev": 0},
            {"asset_id": other["asset_id"], "version_id": other["version"]["id"], "expected_rev": 0},
        ]
        with self.assertRaises(WorkbenchError):
            Production(self.service).adopt_batch("batch-all-or-none", items)
        snapshot = self.service.workbench(self.project)
        self.assertEqual(snapshot["assets"][0]["adoption"]["adoption_rev"], 0)
        batch = Production(self.service).batch("batch-work-inputs", self.project, "local.crop@1", [
            {"base_version_id": self.version, "params": {"x": 0, "y": 0, "width": 100, "height": 100}},
            {"base_version_id": self.version, "params": {"x": 0, "y": 0, "width": 9999, "height": 100}},
        ])
        self.assertIn("work", batch["items"][0])
        self.assertIn("error", batch["items"][1])

    def test_work_captures_project_style_revision_without_rewriting_previous_tasks(self):
        self.collab.publish_spec("style-first-key", self.project, "昼间金色", 0)
        first = self.service.crop(self.project, "style-first-task", self.version, {"x": 0, "y": 0, "width": 100, "height": 100})
        self.collab.publish_spec("style-second-key", self.project, "夜间蓝色，保留轮廓", 1)
        second = self.service.crop(self.project, "style-second-task", self.version, {"x": 0, "y": 0, "width": 100, "height": 100})
        self.assertEqual(self.service.work(first["id"])["context"]["spec"], {"rev": 1, "text": "昼间金色"})
        self.assertEqual(self.service.work(second["id"])["context"]["spec"]["rev"], 2)


class SchemaUpgrade(unittest.TestCase):
    def test_first_png_database_upgrades_without_resetting_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with closing(sqlite3.connect(root / DB_NAME)) as db:
                db.executescript(SCHEMA)
                db.execute(f"PRAGMA application_id={APPLICATION_ID}")
                db.execute("PRAGMA user_version=1")
                db.execute("INSERT INTO meta VALUES('epoch','existing-workspace')")
                db.execute("INSERT INTO projects VALUES('project-existing','旧项目','2026-01-01')")
                db.commit()
            ws = Workspace(root)
            self.assertEqual(ws.epoch, "existing-workspace")
            with ws.transaction() as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
                self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
                self.assertEqual(db.execute("SELECT title FROM projects").fetchone()[0], "旧项目")


if __name__ == "__main__":
    unittest.main()
