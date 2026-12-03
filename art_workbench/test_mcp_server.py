"""Real MCP pipes into one temporary HTTP production service."""
import base64
from io import BytesIO
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
import unittest

from PIL import Image

from .cli import Client
from .mcp_server import PREFIX, StdioServer, serialize

ROOT = Path(__file__).resolve().parent.parent


class Pipe:
    def __init__(self, command, cwd=ROOT):
        self.process = subprocess.Popen(
            command, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        self.lines = Queue()
        Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            self.lines.put(line)

    def send(self, value):
        self.process.stdin.write(serialize(value) + "\n")
        self.process.stdin.flush()

    def next(self):
        return json.loads(self.lines.get(timeout=20))

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
        self.process.communicate(timeout=10)


class MCPFlow(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_root = Path(self.temp.name) / "mcp-workspace"
        self.service = Pipe([sys.executable, "-X", "utf8", "-m", "art_workbench", "serve",
                             "--port", "0", "--data-root", str(self.data_root)])
        self.addCleanup(self.service.close)
        self.origin = self.service.lines.get(timeout=15).strip()
        self.port = int(self.origin.rsplit(":", 1)[1])
        self.client = Client(self.port)
        self.mcp = Pipe([sys.executable, "-X", "utf8", "-m", "art_workbench", "mcp", "--port", str(self.port)])
        self.addCleanup(self.mcp.close)
        self.counter = 0

    def request(self, method, params=None, modern=False):
        self.counter += 1
        args = dict(params or {})
        if modern:
            args["_meta"] = {PREFIX + "protocolVersion": "2026-07-28", PREFIX + "clientCapabilities": {}}
        self.mcp.send({"jsonrpc": "2.0", "id": self.counter, "method": method, "params": args})
        result = self.mcp.next()
        self.assertEqual(result.get("id"), self.counter)
        self.assertEqual(result.get("jsonrpc"), "2.0")
        return result

    def call(self, name, args, modern=False):
        response = self.request("tools/call", {"name": name, "arguments": args}, modern=modern)
        self.assertNotIn("error", response, response)
        result = response["result"]
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        return result["structuredContent"]

    def test_initialized_stdio_produces_real_shared_asset_and_preserves_cas(self):
        init = self.request("initialize", {
            "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"},
        })
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        self.mcp.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools = self.request("tools/list")["result"]["tools"]
        self.assertTrue({"art_import_png", "art_submit", "art_control", "art_adopt", "art_export"} <=
                        {t["name"] for t in tools})
        epoch = self.call("art_workspace", {})["workspace_epoch"]
        summary = self.call("art_workspace", {"detail": "summary"})
        self.assertEqual(summary["workspace_epoch"], epoch)
        self.assertTrue(all("schema" not in method and "params_schema" not in method for method in summary["available_methods"]))
        project = self.call("art_project", {
            "title": "MCP 真实制作", "command_key": "mcp-project-key", "workspace_epoch": epoch,
        })["id"]
        with BytesIO() as buffer:
            Image.new("RGBA", (32, 24), (20, 80, 180, 128)).save(buffer, format="PNG")
            image = buffer.getvalue()
        imported = self.call("art_import_png", {
            "project_id": project, "name": "MCP原件.png", "data_base64": base64.b64encode(image).decode(),
            "command_key": "mcp-import-key", "workspace_epoch": epoch,
        })
        base = imported["version"]["id"]
        full_version = self.call("art_version", {"version_id": base})
        small_version = self.call("art_version", {"version_id": base, "detail": "summary"})
        self.assertEqual(full_version["version"], small_version["version"])
        self.assertEqual(small_version["file_count"], len(full_version["files"]))
        self.assertNotIn("files", small_version)
        arguments = {"project_id": project, "base_version_id": base,
                     "rect": {"x": 2, "y": 2, "width": 20, "height": 17},
                     "command_key": "mcp-crop-key", "workspace_epoch": epoch}
        work = self.call("art_crop", arguments)["id"]
        self.assertEqual(self.call("art_crop", arguments)["id"], work)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            state = self.call("art_work", {"work_id": work})
            if state["state"] == "ready":
                break
            time.sleep(.03)
        else:
            self.fail("MCP crop never completed")
        self.call("art_adopt", {
            "asset_id": imported["asset_id"], "version_id": state["version_id"], "expected_rev": 0,
            "command_key": "mcp-adopt-key", "workspace_epoch": epoch,
        })
        snapshot = self.client.read(f"/api/v2/projects/{project}/workbench")
        self.assertEqual(len(snapshot["assets"][0]["versions"]), 2)
        self.assertEqual(snapshot["assets"][0]["adoption"]["version_id"], state["version_id"])
        delivered = self.call("art_export", {
            "project_id": project, "version_id": state["version_id"],
            "command_key": "mcp-export-key", "workspace_epoch": epoch,
        })
        self.assertTrue(delivered["download_url"].startswith(self.origin))
        wrong = self.request("tools/call", {"name": "art_adopt", "arguments": {
            "asset_id": imported["asset_id"], "version_id": base, "expected_rev": 0,
            "command_key": "mcp-stale-key", "workspace_epoch": epoch,
        }})["result"]
        self.assertTrue(wrong["isError"])
        self.assertEqual(wrong["structuredContent"]["error"]["code"], "adoption_changed")
        changed = self.request("tools/call", {"name": "art_project", "arguments": {
            "title": "不可误提交", "command_key": "mcp-changed-epoch-key", "workspace_epoch": "old-workspace",
        }})["result"]
        self.assertEqual(changed["structuredContent"]["error"]["code"], "workspace_changed")
        self.assertEqual(len(self.client.read("/api/v2/projects")), 1)

    def test_modern_discovery_metadata_validation_and_notifications(self):
        missing = self.request("tools/list")
        self.assertEqual(missing["error"]["code"], -32602)
        discovery = self.request("server/discover", modern=True)["result"]
        self.assertEqual(discovery["resultType"], "complete")
        self.assertIn("2026-07-28", discovery["supportedVersions"])
        self.assertIn(PREFIX + "serverInfo", discovery["_meta"])
        self.assertTrue(self.request("tools/list", modern=True)["result"]["tools"])
        self.mcp.send({"jsonrpc": "2.0", "method": "notifications/not-supported", "params": {}})
        self.assertEqual(self.request("ping", modern=True)["result"]["resultType"], "complete")
        error = self.request("tools/call", {"name": "art_approve", "arguments": {
            "work_id": "work_" + "1" * 32, "proposal_hash": "proposal-1", "user_confirmed": False,
            "command_key": "mcp-no-approval-key", "workspace_epoch": "unknown",
        }}, modern=True)["result"]
        self.assertTrue(error["isError"])
        self.assertEqual(error["structuredContent"]["error"]["code"], "invalid_tool_arguments")


class Cancellation(unittest.TestCase):
    def test_transport_cancellation_suppresses_response_without_claiming_stop(self):
        from concurrent.futures import ThreadPoolExecutor
        class BlockingTools:
            def __init__(self):
                self.started, self.release = Event(), Event()
            def call(self, name, args, cancelled):
                self.started.set()
                self.release.wait(2)
                return {"content": [{"type": "text", "text": "already stored"}], "isError": False}
        tools, output = BlockingTools(), BytesIO()
        from io import TextIOWrapper
        text = TextIOWrapper(output, encoding="utf-8", write_through=True)
        server = StdioServer(tools, text)
        with ThreadPoolExecutor(2) as pool:
            server.request({"jsonrpc": "2.0", "id": 71, "method": "tools/call", "params": {
                "name": "blocking", "arguments": {},
                "_meta": {PREFIX + "protocolVersion": "2026-07-28", PREFIX + "clientCapabilities": {}},
            }}, pool)
            self.assertTrue(tools.started.wait(2))
            server.request({"jsonrpc": "2.0", "method": "notifications/cancelled",
                            "params": {"requestId": 71}}, pool)
            tools.release.set()
        self.assertEqual(output.getvalue(), b"")
        text.detach()


if __name__ == "__main__":
    unittest.main()
