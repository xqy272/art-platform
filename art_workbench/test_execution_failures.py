"""Counting local providers prove execution contracts, not generation quality."""
import base64
from contextlib import closing
from email.parser import BytesParser
from email.policy import default as mail_policy
import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import sqlite3
import tempfile
from threading import Event, Lock, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

from .cli import Client
from .agent_runtime import AgentRuntime
from .collaboration import Collaboration
from .connections import Connections
from .errors import WorkbenchError
from .lifecycle import Lifecycle, unpack
from .production import Production
from .server import ArtHTTPServer
from .service import ArtService, LocalWorker
from .workspace import APPLICATION_ID, DB_NAME, SCHEMA, Workspace, prepare_root, sha, timestamp


def image_bytes():
    with BytesIO() as buffer:
        Image.new("RGBA", (24, 32), (120, 80, 10, 180)).save(buffer, format="PNG")
        return buffer.getvalue()


class CountingProvider:
    def __init__(self, response_kind="normal"):
        self.mode = response_kind
        self.calls, self.lock = [], Lock()
        self.accepted, self.release = Event(), Event()
        self.png = image_bytes()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                with owner.lock:
                    owner.calls.append({"path": self.path, "body": raw,
                                        "content_type": self.headers.get("Content-Type"),
                                        "authorization": self.headers.get("Authorization")})
                owner.accepted.set()
                if owner.mode == "stream-held":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for value in (
                        {"type": "response.created", "response": {"id": "provider-original-stream"}},
                        {"type": "response.output_text.delta", "item_id": "text", "delta": "已写入的局部说明"},
                    ):
                        self.wfile.write(b"data: " + json.dumps(value, ensure_ascii=False).encode() + b"\n\n")
                    self.wfile.flush()
                    owner.release.wait(10)
                    final = {"type": "response.completed", "response": owner.response}
                    try:
                        self.wfile.write(b"data: " + json.dumps(final).encode() + b"\n\ndata: [DONE]\n\n")
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                if owner.mode == "held":
                    owner.release.wait(10)
                if owner.mode == "drop":
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.connection.close()
                    return
                value = getattr(owner, "response", None) or {
                    "id": "provider-exact-id", "usage": {"images": 1},
                    "data": [{"b64_json": base64.b64encode(owner.png).decode()}],
                }
                payload = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload) + (500 if owner.mode == "truncated" else 0)))
                self.end_headers()
                self.wfile.write(payload[:17] if owner.mode == "truncated" else payload)
                self.wfile.flush()
                if owner.mode == "truncated":
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.connection.close()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class ExecutionBoundaries(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ws = Workspace(prepare_root(self.root / "workspace"))
        self.service, self.connections = ArtService(self.ws), Connections(self.ws)
        self.production = Production(self.service)
        self.project = self.service.create_project("execution-project-key", "真实请求边界")["id"]
        self.original = self.service.import_png(self.project, "execution-import-key", "原件.png", image_bytes())
        self.base = self.original["version"]["id"]

    def provider(self, mode="normal"):
        provider = CountingProvider(mode)
        self.addCleanup(provider.close)
        return provider

    def configure(self, provider, *, key="execution-connection-key", **values):
        return self.connections.save(key, {"kind": "image", "name": "计数服务", "model": "old-model",
                                           "api_key": "old-provider-key", "base_url": provider.url, **values})

    def proposed(self, key="execution-work-key", prompt="保持旅人身份"):
        return self.production.submit(key, self.project, "provider.generate@1", None,
                                      {"prompt": prompt, "size": "24x32"}, [])

    def approve(self, work, key="execution-approve-key"):
        return self.production.control(key, work["id"], {"action": "approve", "proposal_hash": work["proposal_hash"]})

    def test_response_lost_after_acceptance_does_not_auto_retry_or_release_budget(self):
        provider = self.provider("drop")
        self.configure(provider)
        work = self.proposed()
        self.approve(work)
        self.production.run(self.production.claim())
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(self.service.work(work["id"])["state"], "acceptance_unknown")
        with self.ws.transaction() as db:
            request = db.execute("SELECT state FROM external_requests WHERE work_id=?", (work["id"],)).fetchone()
            limits = db.execute("SELECT reserved,settled FROM project_limits WHERE project_id=?", (self.project,)).fetchone()
        self.assertEqual(request["state"], "acceptance_unknown")
        self.assertEqual(tuple(limits), (1, 0))
        self.production.recover()
        self.assertIsNone(self.production.claim())
        with self.assertRaises(WorkbenchError) as error:
            self.production.control("unknown-resume-key", work["id"], {"action": "resume"})
        self.assertEqual(error.exception.code, "acceptance_unknown")
        self.assertEqual(len(provider.calls), 1)

    def test_truncated_http_response_is_unknown_and_not_resubmitted(self):
        provider = self.provider("truncated")
        self.configure(provider)
        work = self.proposed()
        self.approve(work)
        self.production.run(self.production.claim())
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(self.service.work(work["id"])["state"], "acceptance_unknown")
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT state FROM external_requests WHERE work_id=?",
                                        (work["id"],)).fetchone()[0], "acceptance_unknown")
        with self.assertRaises(WorkbenchError):
            self.production.control("truncated-resume-key", work["id"], {"action": "resume"})
        self.assertEqual(len(provider.calls), 1)

    def test_change_after_approval_requires_a_new_exact_approval(self):
        provider = self.provider()
        self.configure(provider)
        work = self.proposed()
        self.approve(work)
        steered = self.production.control("steer-prepared-key", work["id"], {
            "action": "steer", "seen_plan_rev": 1,
            "params": {"prompt": "换成新的目标", "size": "24x32"},
        })
        self.assertEqual(steered["state"], "waiting_approval")
        self.assertIsNone(self.production.claim())
        self.assertEqual(provider.calls, [])
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT reserved FROM project_limits WHERE project_id=?",
                                        (self.project,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT state FROM external_requests").fetchone()[0], "cancelled")
        with self.assertRaises(WorkbenchError) as error:
            self.production.control("stale-proposal-approval", work["id"],
                                    {"action": "approve", "proposal_hash": work["proposal_hash"]})
        self.assertEqual(error.exception.code, "proposal_changed")

    def test_connection_update_keeps_inflight_endpoint_model_and_secret(self):
        first, second = self.provider(), self.provider()
        connection = self.configure(first)
        original = self.proposed("original-connection-work")
        self.approve(original, "original-connection-approval")
        self.configure(second, key="changed-provider-config", id=connection["id"], config_version=1,
                       model="new-model", api_key="new-provider-key")
        subsequent = self.proposed("subsequent-connection-work")
        self.approve(subsequent, "subsequent-connection-approval")
        self.production.run(self.production.claim())
        self.production.run(self.production.claim())
        self.assertEqual(len(first.calls), 1)
        self.assertEqual(len(second.calls), 1)
        self.assertEqual(json.loads(first.calls[0]["body"])["model"], "old-model")
        self.assertEqual(first.calls[0]["authorization"], "Bearer old-provider-key")
        self.assertEqual(json.loads(second.calls[0]["body"])["model"], "new-model")
        self.assertEqual(second.calls[0]["authorization"], "Bearer new-provider-key")
        self.assertNotIn("provider-key", serialize_public(self.service.workbench(self.project), self.connections.list()))
        with self.ws.transaction() as db:
            self.assertEqual(tuple(db.execute("SELECT reserved,settled FROM project_limits WHERE project_id=?",
                                               (self.project,)).fetchone()), (0, 2))

    def test_space_recovers_before_dispatch_and_after_receipt_without_another_post(self):
        provider = self.provider()
        self.configure(provider)
        work = self.proposed()
        with patch("art_workbench.workspace.shutil.disk_usage", return_value=SimpleNamespace(free=1)):
            with self.assertRaises(WorkbenchError) as error:
                self.approve(work)
            self.assertEqual(error.exception.code, "workspace_disk_full")
        self.approve(work)

        self.production.claim()  # Simulate a process exit ahead of the dispatch transaction.
        self.production.recover()
        with patch("art_workbench.workspace.shutil.disk_usage", return_value=SimpleNamespace(free=1)):
            self.production.run(self.production.claim())
        self.assertEqual(self.service.work(work["id"])["state"], "paused")
        self.assertEqual(provider.calls, [])
        self.production.control("space-retry-dispatch", work["id"], {"action": "resume"})

        write = self.ws._write_blob
        def no_space_for_candidate(data):
            if data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise OSError(errno.ENOSPC, "test storage fault")
            return write(data)
        with patch.object(self.ws, "_write_blob", side_effect=no_space_for_candidate):
            self.production.run(self.production.claim())
        self.assertEqual(self.service.work(work["id"])["state"], "paused")
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(self.service.version_media(self.base), image_bytes())
        self.production.control("space-retry-publication", work["id"], {"action": "resume"})
        self.production.run(self.production.claim())
        self.assertEqual(self.service.work(work["id"])["state"], "ready")
        self.assertEqual(len(provider.calls), 1)
        with self.ws.transaction() as db:
            self.assertEqual(tuple(db.execute("SELECT reserved,settled FROM project_limits WHERE project_id=?",
                                               (self.project,)).fetchone()), (0, 1))

    def test_generation_only_model_rejects_edit_without_creating_a_request(self):
        provider = self.provider()
        self.configure(provider, defaults={"image_edit": False})
        methods = {m["id"]: m for m in self.service.methods()}
        self.assertTrue(methods["provider.generate@1"]["available"])
        self.assertFalse(methods["provider.edit@1"]["available"])
        with self.assertRaises(WorkbenchError) as error:
            self.production.submit("blocked-edit-work", self.project, "provider.edit@1", self.base, {"prompt": "换局部"})
        self.assertEqual(error.exception.code, "image_edit_unavailable")
        self.assertEqual(provider.calls, [])
        self.assertEqual(self.service.workbench(self.project)["work"], [])

    def test_hard_preserve_sends_a_transparent_writable_mask_and_checks_rgba(self):
        provider = self.provider()
        connection = self.configure(provider)
        mask = Image.new("L", (24, 32))
        mask.paste(255, (12, 0, 24, 32))
        with BytesIO() as buffer:
            mask.save(buffer, format="PNG")
            mask_id = self.service.import_png(self.project, "edit-mask-import", "可写区.png", buffer.getvalue())["version"]["id"]
        with BytesIO() as buffer:
            Image.new("RGBA", mask.size, (255, 0, 0, 0)).save(buffer, format="PNG")
            provider.png = buffer.getvalue()
        work = self.production.submit("image-hard-mask-work", self.project, "provider.edit@1", self.base,
            {"prompt": "改右侧", "size": "24x32", "hard_preserve": True}, [{"role": "mask", "version_id": mask_id}])
        self.approve(work)
        self.connections.save("change-live-connection-type", {
            "id": connection["id"], "config_version": 1, "kind": "chat", "name": "新用途",
            "model": "chat-model", "base_url": provider.url,
        })
        self.production.run(self.production.claim())
        self.assertEqual(len(provider.calls), 1)
        call = provider.calls[0]
        self.assertTrue(call["path"].endswith("/images/edits"))
        packet = BytesParser(policy=mail_policy).parsebytes(
            b"Content-Type: " + call["content_type"].encode() + b"\r\n\r\n" + call["body"])
        part = next(item for item in packet.iter_parts() if item.get_param("name", header="content-disposition") == "mask")
        with Image.open(BytesIO(part.get_payload(decode=True))) as sent:
            self.assertEqual([sent.getpixel(p)[3] for p in ((0, 0), (23, 0))], [255, 0])
        candidate = self.service.work(work["id"])["version_id"]
        with Image.open(BytesIO(self.service.version_media(candidate))) as final, Image.open(BytesIO(image_bytes())) as before:
            self.assertEqual(final.crop((0, 0, 12, 32)).tobytes(), before.crop((0, 0, 12, 32)).tobytes())
            self.assertEqual(final.getpixel((23, 0)), (255, 0, 0, 0))

    def test_stopped_generation_late_receipt_cannot_publish_or_adopt(self):
        provider = self.provider("held")
        self.configure(provider)
        work = self.proposed()
        self.approve(work)
        claimed = self.production.claim()
        runner = Thread(target=self.production.run, args=(claimed,), daemon=True)
        runner.start()
        try:
            self.assertTrue(provider.accepted.wait(5))
            self.production.control("stop-in-flight-key", work["id"], {"action": "stop"})
        finally:
            provider.release.set()
            runner.join(10)
        self.assertFalse(runner.is_alive())
        self.assertEqual(self.service.work(work["id"])["state"], "stopped")
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(len(self.service.workbench(self.project)["assets"]), 1)
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM versions WHERE work_id=?", (work["id"],)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT state FROM external_requests WHERE work_id=?",
                                        (work["id"],)).fetchone()[0], "completed")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM adoption").fetchone()[0], 0)

    def test_snapshot_cursor_continues_without_duplicates_and_future_cursor_resets(self):
        worker = LocalWorker(self.service)
        with ArtHTTPServer(0, self.service, worker) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                client = Client(server.server_port)
                snapshot = client.read(f"/api/v2/projects/{self.project}/workbench")
                after = snapshot["cursor"]["seq"]
                self.service.adopt(self.original["asset_id"], "event-adopt-key", self.base, 0)
                path = f"/api/v2/projects/{self.project}/events?after={after}&epoch={self.ws.epoch}"
                first = client.read(path)
                self.assertEqual(first, client.read(path))
                self.assertEqual(len(first["events"]), 1)
                self.assertEqual(first["events"][0]["kind"], "asset.adopted")
                self.assertEqual(client.read(
                    f"/api/v2/projects/{self.project}/events?after={first['seq']}&epoch={self.ws.epoch}")["events"], [])
                with self.assertRaises(WorkbenchError) as error:
                    client.read(f"/api/v2/projects/{self.project}/events?after=999999&epoch={self.ws.epoch}")
                self.assertEqual(error.exception.code, "reset_required")
            finally:
                server.shutdown()
                thread.join()

    def test_agent_resume_does_not_execute_the_same_completed_tool_again(self):
        provider = self.provider()
        self.connections.save("chat-execution-config", {
            "kind": "chat", "name": "工具断点计数器", "model": "fixture", "base_url": provider.url,
            "defaults": {"max_requests": 1},
        })
        provider.response = {"id": "exact-chat-response", "usage": {"output_tokens": 10}, "output": [{
            "type": "function_call", "status": "completed", "name": "submit_work", "call_id": "stable-crop-call",
            "arguments": json.dumps({"method": "local.crop@1", "base_version_id": self.base,
                                    "params": {"x": 2, "y": 2, "width": 20, "height": 17}}),
        }]}
        collaboration = Collaboration(self.service)
        conv = collaboration.create("execution-turn-create", self.project, "续作不重复")["id"]
        sent = collaboration.send("execution-turn-send", conv, {
            "text": "请把原图裁小", "parent_id": None, "mode": "execute", "refs": [],
        })
        runtime = AgentRuntime(self.service)
        self.addCleanup(runtime.pool.shutdown)
        runtime.run(runtime.claim())
        with self.ws.transaction() as db:
            first = db.execute("SELECT id FROM work_orders").fetchall()
            self.assertEqual(len(first), 1)
            self.assertEqual(db.execute("SELECT state FROM chat_turns WHERE id=?",
                                        (sent["turn_id"],)).fetchone()[0], "interrupted")
        collaboration.control("execution-turn-resume", sent["turn_id"], "resume")
        runtime.run(runtime.claim())
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT id FROM work_orders").fetchone()[0], first[0]["id"])
            checkpoint = dict(db.execute("SELECT * FROM agent_steps WHERE turn_id=?", (sent["turn_id"],)).fetchone())
        lifecycle = Lifecycle(self.service)
        response = self.ws.read_blob(checkpoint["response_blob"])
        self.assertIn(b"stable-crop-call", response)
        restored = lifecycle.restore(lifecycle.backup(), self.root / "restored-checkpoint")
        receiver = ArtService(Workspace(Path(restored["data_root"])))
        self.assertEqual(receiver.workspace.read_blob(checkpoint["response_blob"]), response)
        with receiver.workspace.transaction() as db:
            outputs = db.execute("SELECT outputs FROM agent_steps WHERE turn_id=?", (sent["turn_id"],)).fetchone()[0]
            self.assertIn(first[0]["id"], outputs)
        destination = ArtService(Workspace(prepare_root(self.root / "portable-checkpoint")))
        imported = Lifecycle(destination).import_project("checkpoint-project-import", lifecycle.export_project(self.project))
        mapping = imported["id_map"]
        with destination.workspace.transaction() as db:
            moved = db.execute("SELECT * FROM agent_steps WHERE turn_id=?", (mapping[sent["turn_id"]],)).fetchone()
            self.assertIsNotNone(moved)
            self.assertIn(mapping[first[0]["id"]], moved["outputs"])
            self.assertNotIn(first[0]["id"], moved["outputs"])
        self.assertEqual(destination.workspace.read_blob(checkpoint["response_blob"]), response)

    def test_project_move_resumes_prepared_local_tool_with_mapped_versions_and_original_receipt(self):
        provider = self.provider()
        config = {"kind": "chat", "name": "可迁移对话", "model": "checkpoint-fixture",
                  "base_url": provider.url, "defaults": {"max_requests": 1}}
        source_connection = self.connections.save("checkpoint-source-connector", {
            **config, "api_key": "checkpoint-origin-secret",
        })
        collaboration = Collaboration(self.service)
        conv = collaboration.create("pending-checkpoint-conversation", self.project, "移交后接续")["id"]
        sent = collaboration.send("pending-checkpoint-send", conv, {
            "text": self.base, "parent_id": None, "mode": "execute",
            "refs": [{"version_id": self.base, "purpose": "base"}],
        })
        source_runtime = AgentRuntime(self.service)
        self.addCleanup(source_runtime.pool.shutdown)
        source_turn = source_runtime.claim()
        frozen_connection = self.connections.selected("chat", source_connection["id"], 1)
        request_id = source_runtime.external(source_turn, frozen_connection, {"fixture": "checkpoint-before-tool"})
        source_runtime.checkpoint_response(source_turn, 0, request_id, {
            "id": self.base,  # Provider ID and user-visible text are not object references.
            "status": "completed",
            "output": [
                {"type": "message", "content": [{"type": "output_text", "text": self.base}]},
                {"type": "function_call", "status": "completed", "name": "submit_work",
                 "call_id": "pending-crop-call", "arguments": json.dumps({
                     "method": "local.crop@1", "base_version_id": self.base,
                     "params": {"x": 2, "y": 2, "width": 20, "height": 17},
                     "refs": [{"role": "reference", "version_id": self.base}],
                 })},
            ],
        })
        with self.ws.transaction() as db:
            original = dict(db.execute("SELECT * FROM external_requests WHERE id=?", (request_id,)).fetchone())
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 0)
        digest = json.loads(original["receipt"])["response_blob"]
        raw = self.ws.read_blob(digest)
        package = Lifecycle(self.service).export_project(self.project)
        _, files = unpack(package)
        project_payload = files["project.json"].decode()
        self.assertNotIn("checkpoint-origin-secret", project_payload)
        self.assertNotIn("credential_ref", project_payload)

        blocked = ArtService(Workspace(prepare_root(self.root / "checkpoint-blocked")))
        Connections(blocked.workspace).save("wrong-checkpoint-connector", {**config, "model": "wrong-model"})
        unresolved = Lifecycle(blocked).import_project("checkpoint-unresolved-import", package)["id_map"]
        with self.assertRaises(WorkbenchError) as error:
            Collaboration(blocked).control("checkpoint-unresolved-resume", unresolved[sent["turn_id"]], "resume")
        self.assertEqual(error.exception.code, "connection_mapping_required")
        self.assertEqual(provider.calls, [])

        destination = ArtService(Workspace(prepare_root(self.root / "checkpoint-resolved")))
        destination_connection = Connections(destination.workspace).save("equivalent-checkpoint-connector", {
            **config, "api_key": "checkpoint-local-secret",
        })
        lifecycle = Lifecycle(destination)
        result = lifecycle.import_project("checkpoint-pending-import", package)
        self.assertFalse(result["dispatch_resumed"])
        mapping = result["id_map"]
        new_turn, new_base = mapping[sent["turn_id"]], mapping[self.base]
        with destination.workspace.transaction() as db:
            step = dict(db.execute("SELECT * FROM agent_steps WHERE turn_id=?", (new_turn,)).fetchone())
            turn = db.execute("SELECT * FROM chat_turns WHERE id=?", (new_turn,)).fetchone()
            archived = db.execute("SELECT * FROM external_requests WHERE id=?", (mapping[request_id],)).fetchone()
            message = db.execute("SELECT text FROM messages WHERE id=?", (mapping[sent["message_id"]],)).fetchone()
            self.assertEqual((turn["state"], turn["connection_id"]), ("interrupted", destination_connection["id"]))
            self.assertEqual(archived["receipt"], original["receipt"])
            self.assertEqual(archived["provider_id"], original["provider_id"])
            self.assertEqual(message["text"], self.base)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 0)
        self.assertEqual(destination.workspace.read_blob(digest), raw)
        expected = json.loads(destination.workspace.read_blob(step["response_blob"]))
        self.assertEqual(expected["id"], self.base)
        self.assertEqual(expected["output"][0]["content"][0]["text"], self.base)
        self.assertNotEqual(step["response_blob"], digest)
        args = json.loads(expected["output"][1]["arguments"])
        self.assertEqual(args["base_version_id"], new_base)
        self.assertEqual(args["refs"][0]["version_id"], new_base)
        self.assertEqual(provider.calls, [])

        provider.response = {"id": "resumed-with-original-checkpoint", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "已提交本地裁切。"}]},
        ]}
        destination_runtime = AgentRuntime(destination)
        self.addCleanup(destination_runtime.pool.shutdown)
        self.assertIsNone(destination_runtime.claim())
        Collaboration(destination).control("checkpoint-explicit-resume", new_turn, "resume")
        destination_runtime.run(destination_runtime.claim())
        with destination.workspace.transaction() as db:
            works = db.execute("SELECT base_version_id,origin_turn FROM work_orders").fetchall()
            self.assertEqual([tuple(row) for row in works], [(new_base, new_turn)])
            self.assertEqual(db.execute("SELECT state FROM chat_turns WHERE id=?", (new_turn,)).fetchone()[0], "completed")
        self.assertEqual(len(provider.calls), 1)  # Only the next model step, not the received one.
        self.assertEqual(provider.calls[0]["authorization"], "Bearer checkpoint-local-secret")
        self.assertEqual(destination.workspace.read_blob(digest), raw)

    def test_agent_stop_keeps_partial_text_and_never_executes_late_tool(self):
        provider = self.provider("stream-held")
        self.connections.save("chat-stop-connection", {
            "kind": "chat", "name": "停止计数器", "model": "fixture", "base_url": provider.url,
            "defaults": {"max_requests": 1},
        })
        provider.response = {"id": "provider-original-stream", "status": "completed", "output": [{
            "type": "function_call", "status": "completed", "name": "submit_work", "call_id": "late-tool-call",
            "arguments": json.dumps({"method": "local.crop@1", "base_version_id": self.base,
                                    "params": {"x": 2, "y": 2, "width": 20, "height": 17}}),
        }]}
        collaboration = Collaboration(self.service)
        conv = collaboration.create("stop-stream-conversation", self.project, "在途停止")["id"]
        sent = collaboration.send("stop-stream-send", conv, {
            "text": "制作并说明", "parent_id": None, "mode": "execute", "refs": [],
        })
        runtime = AgentRuntime(self.service)
        self.addCleanup(runtime.pool.shutdown)
        turn = runtime.claim()
        runner = Thread(target=runtime.run, args=(turn,), daemon=True)
        runner.start()
        try:
            self.assertTrue(provider.accepted.wait(5))
            import time
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                state = collaboration.read(conv)
                if any(msg["role"] == "assistant" and "局部说明" in msg["text"] for msg in state["messages"]):
                    break
                time.sleep(.025)
            else:
                self.fail("partial Agent text was not persisted")
            collaboration.control("stop-stream-control", sent["turn_id"], "stop")
        finally:
            provider.release.set()
            runner.join(10)
        self.assertFalse(runner.is_alive())
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT state FROM chat_turns WHERE id=?",
                                        (sent["turn_id"],)).fetchone()[0], "stopped")
            partial = db.execute("SELECT state,text FROM messages WHERE role='assistant'").fetchone()
            self.assertEqual(partial["state"], "interrupted")
            self.assertIn("局部说明", partial["text"])
            self.assertEqual(db.execute("SELECT state FROM external_requests").fetchone()[0], "acceptance_unknown")

    def test_queue_reorders_without_overwriting_immutable_message_branch(self):
        provider = self.provider()
        self.connections.save("chat-queue-connection", {
            "kind": "chat", "name": "队列模型", "model": "fixture", "base_url": provider.url,
        })
        collaboration = Collaboration(self.service)
        conv = collaboration.create("queue-conversation-create", self.project, "排队与分支")["id"]
        active = collaboration.send("queue-active-send", conv, {
            "text": "正在制作原目标", "parent_id": None, "mode": "execute", "refs": [],
        })
        runtime = AgentRuntime(self.service)
        self.addCleanup(runtime.pool.shutdown)
        self.assertEqual(runtime.claim()["id"], active["turn_id"])
        first = collaboration.send("queue-first-send", conv, {
            "text": "下一项的旧文字", "parent_id": active["message_id"], "mode": "queue", "refs": [],
        })
        second = collaboration.send("queue-second-send", conv, {
            "text": "把这一项提前", "parent_id": active["message_id"], "mode": "queue", "refs": [],
        })
        collaboration.queue("queue-edit-first", first["turn_id"], {"action": "edit", "text": "下一项的新文字"})
        collaboration.queue("queue-move-second", second["turn_id"], {"action": "move", "position": 0})
        self.assertIsNone(runtime.claim())
        with self.ws.transaction() as db:
            old = db.execute("SELECT * FROM messages WHERE id=?", (first["message_id"],)).fetchone()
            self.assertEqual(old["text"], "下一项的旧文字")
            replacement = db.execute("SELECT message_id FROM chat_turns WHERE id=?", (first["turn_id"],)).fetchone()[0]
            self.assertNotEqual(replacement, first["message_id"])
            self.assertEqual(db.execute("SELECT text FROM messages WHERE id=?", (replacement,)).fetchone()[0], "下一项的新文字")
        collaboration.control("queue-stop-active", active["turn_id"], "stop")
        self.assertEqual(runtime.claim()["id"], second["turn_id"])


def serialize_public(*values):
    return json.dumps(values, ensure_ascii=False)


class RealSchemaUpgrade(unittest.TestCase):
    def test_upgrade_preserves_work_version_cycle_and_fixed_deliveries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            media = image_bytes()
            digest = sha(media)
            target = root / "blobs" / digest[:2] / digest
            target.parent.mkdir(parents=True)
            target.write_bytes(media)
            now = timestamp()
            with closing(sqlite3.connect(root / DB_NAME)) as db, db:
                db.executescript(SCHEMA)
                db.execute(f"PRAGMA application_id={APPLICATION_ID}")
                db.execute("PRAGMA user_version=1")
                db.execute("INSERT INTO meta VALUES('epoch','v1-real-identity')")
                db.execute("INSERT INTO projects VALUES('project-old','旧真实素材',?)", (now,))
                db.execute("INSERT INTO assets VALUES('asset-old','project-old','旅人.png',?)", (now,))
                db.execute("INSERT INTO versions VALUES('version-original','asset-old',NULL,NULL,24,32,?,?,?)",
                           (digest, len(media), now))
                db.execute(
                    """INSERT INTO work_orders(id,project_id,base_version_id,method,params,state,created_at,updated_at)
                       VALUES('work-old','project-old','version-original','local.crop@1','{}','ready',?,?)""", (now, now))
                db.execute(
                    "INSERT INTO versions VALUES('version-derived','asset-old','version-original','work-old',24,32,?,?,?)",
                    (digest, len(media), now))
                db.execute("INSERT INTO adoption VALUES('asset-old','default','version-derived',3)")
                db.execute("INSERT INTO adoption_history VALUES('asset-old','default',3,'version-derived',?)", (now,))
            ws = Workspace(root)
            self.assertEqual(ws.epoch, "v1-real-identity")
            with ws.transaction() as db:
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(db.execute("SELECT work_id FROM versions WHERE id='version-derived'").fetchone()[0], "work-old")
                self.assertEqual(db.execute("SELECT base_version_id FROM work_orders").fetchone()[0], "version-original")
            service = ArtService(ws)
            self.assertEqual(service.version_media("version-derived"), media)
            self.assertEqual(service.workbench("project-old")["assets"][0]["adoption"]["adoption_rev"], 3)


if __name__ == "__main__":
    unittest.main()
