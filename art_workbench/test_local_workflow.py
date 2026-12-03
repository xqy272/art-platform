"""Independent startup and real media regression; no commercial service."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
from queue import Queue
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener
from zipfile import ZipFile

from PIL import Image

from .media import CROP_METHOD
from .service import ArtService, LocalWorker
from .workspace import Workspace, prepare_root, sha

PACKAGE = Path(__file__).resolve().parent
FIXTURE = PACKAGE / "data" / "samples" / "lantern.png"
RECT = {"x": 20, "y": 20, "width": 393, "height": 761}


class HTTPWorkflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.sandbox = Path(temp.name)
        self.root = self.sandbox / "新美术工作区"
        package = self.sandbox / PACKAGE.name
        package.mkdir()
        for file in PACKAGE.glob("*.py"):
            if not file.name.startswith("test_"):
                shutil.copy2(file, package / file.name)
        self.stop_process = None
        self.addCleanup(self.stop)
        self.start()

    def start(self):
        self.process = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-m", "art_workbench", "serve", "--port", "0", "--data-root", str(self.root)],
            cwd=self.sandbox, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.stop_process = self.process
        line = Queue()
        Thread(target=lambda: line.put(self.process.stdout.readline()), daemon=True).start()
        self.url = line.get(timeout=15).strip()
        if not self.url.startswith("http://127.0.0.1:"):
            self.fail(self.process.communicate(timeout=5)[1])
        self.bootstrap = self.request("/api/v2/bootstrap")[1]

    def stop(self):
        if self.stop_process:
            self.stop_process.terminate()
            self.stop_process.communicate(timeout=10)
            self.stop_process = None

    def request(self, path, *, body=None, method="GET", key="example-command-key", extra=None, raw=False):
        headers = {}
        if method != "GET":
            headers = {
                "Idempotency-Key": key, "X-Workbench-Token": self.bootstrap["write_token"],
                "X-Workspace-Epoch": self.bootstrap["store_epoch"],
                "Content-Type": "application/json",
            }
        headers.update(extra or {})
        if isinstance(body, dict):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        opener = build_opener(ProxyHandler({}))
        req = Request(self.url + path, data=body, method=method, headers=headers)
        try:
            response = opener.open(req, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            data = response.read()
            return response.code, data if raw and response.code < 400 else json.loads(data)

    def project(self, title, key):
        status, project = self.request("/api/v2/projects", method="POST", body={"title": title}, key=key)
        self.assertEqual(status, 201, project)
        return project["id"]

    def upload(self, project, name, data, key):
        return self.request(
            f"/api/v2/projects/{project}/imports", method="POST", key=key, body=data,
            extra={"X-File-Name": quote(name), "Content-Type": "image/png"},
        )

    def eventual_ready(self, work_id):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            status, work = self.request(f"/api/v2/work-orders/{work_id}")
            self.assertEqual(status, 200, work)
            if work["state"] not in {"queued", "running"}:
                self.assertEqual(work["state"], "ready", work)
                return work
            time.sleep(0.03)
        self.fail("crop never reached a result")

    def test_real_image_and_frozen_export_survive_restart(self):
        original = FIXTURE.read_bytes()
        project = self.project("提灯生产", "new-project-lantern")
        status, uploaded = self.upload(project, "森林提灯.png", original, "lantern-import-1")
        self.assertEqual(status, 201, uploaded)
        v1 = uploaded["version"]["id"]
        self.assertEqual(uploaded["version"]["sha256"], sha(original))
        body = {"project_id": project, "base_version_id": v1, "method": CROP_METHOD, "rect": RECT}

        with ThreadPoolExecutor(2) as pool:
            answers = list(pool.map(lambda _: self.request(
                "/api/v2/work-orders", method="POST", key="same-crop-command", body=body,
            ), range(2)))
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(answers[0][0], 202)
        work_id = answers[0][1]["id"]
        conflict, _ = self.request("/api/v2/work-orders", method="POST", key="same-crop-command",
                                   body={**body, "rect": {**RECT, "x": 21}})
        self.assertEqual(conflict, 409)
        v2 = self.eventual_ready(work_id)["version_id"]
        status, cropped_png = self.request(f"/api/v2/versions/{v2}/media", raw=True)
        self.assertEqual(status, 200)
        with Image.open(BytesIO(cropped_png)) as crop, Image.open(BytesIO(original)) as source:
            self.assertEqual(crop.size, (393, 761))
            for point in ((0, 0), (53, 211), (196, 380), (392, 760)):
                self.assertEqual(crop.getpixel(point), source.getpixel((point[0] + 20, point[1] + 20)))

        adopt = f"/api/v2/assets/{uploaded['asset_id']}/adoption/default"
        status, adoption = self.request(adopt, method="PUT", key="adopt-lantern-crop",
                                        body={"version_id": v2}, extra={"If-Match": '"adopt-0"'})
        self.assertEqual((status, adoption["adoption_rev"]), (200, 1))
        status, stale = self.request(adopt, method="PUT", key="another-window-stale",
                                     body={"version_id": v1}, extra={"If-Match": '"adopt-0"'})
        self.assertEqual((status, stale["error"]["version_id"]), (412, v2))
        status, delivery = self.request("/api/v2/deliveries", method="POST", key="deliver-lantern-1",
                                        body={"version_id": v2, "project_id": project})
        self.assertEqual(status, 201, delivery)
        self.assertEqual(self.request(adopt, method="PUT", key="adopt-original-next",
                                      body={"version_id": v1}, extra={"If-Match": '"adopt-1"'})[0], 200)

        old = self.bootstrap
        self.stop()
        self.start()
        self.assertEqual(self.bootstrap["store_epoch"], old["store_epoch"])
        self.assertNotEqual(self.bootstrap["write_token"], old["write_token"])
        status, snapshot = self.request(f"/api/v2/projects/{project}/workbench")
        self.assertEqual(status, 200)
        self.assertEqual(len(snapshot["work"]), 1)
        self.assertEqual(len(snapshot["assets"][0]["versions"]), 2)
        self.assertEqual(snapshot["assets"][0]["adoption"]["version_id"], v1)
        status, package = self.request(delivery["download_url"], raw=True)
        self.assertEqual((status, sha(package)), (200, delivery["sha256"]))
        with ZipFile(BytesIO(package)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["version_id"], v2)
            self.assertEqual(archive.read("source/original.png"), original)
            self.assertEqual(archive.read("asset/output.png"), cropped_png)
            for file in manifest["files"]:
                self.assertEqual(file["sha256"], sha(archive.read(file["path"])))

    def test_import_identity_and_workspace_guard(self):
        original = FIXTURE.read_bytes()
        project = self.project("第一次导入", "project-one-command")
        other = self.project("另一个项目", "project-two-command")
        status, first = self.upload(project, "提灯.png", original, "first-img-command")
        self.assertEqual(status, 201)
        _, same = self.upload(project, "提灯副本.png", original, "second-img-command")
        self.assertEqual(same["same_content_asset_id"], first["asset_id"])
        self.assertNotEqual(same["asset_id"], first["asset_id"])
        with BytesIO() as buffer:
            Image.new("RGBA", (17, 15), (40, 30, 90, 110)).save(buffer, format="PNG")
            alternative = buffer.getvalue()
        status, third = self.upload(project, "提灯.png", alternative, "third-img-command")
        self.assertEqual(status, 201)
        self.assertNotEqual(third["version"]["sha256"], first["version"]["sha256"])
        self.assertEqual(self.upload(project, "坏.png", original[:70], "broken-img-command")[0], 422)
        self.assertEqual(self.request("/api/v2/work-orders", method="POST", key="wrong-project-command",
                                      body={"project_id": other, "base_version_id": first["version"]["id"],
                                            "method": CROP_METHOD, "rect": RECT})[0], 404)
        self.assertEqual(self.request("/api/v2/projects", method="POST", key="previous-epoch-write",
                                      body={"title": "其他工作区"}, extra={"X-Workspace-Epoch": "old"})[0], 409)

    def test_non_workbench_directory_is_not_written(self):
        other_root = self.sandbox / "old-data"
        other_root.mkdir()
        (other_root / "studio.sqlite3").write_bytes(b"keep")
        attempt = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "art_workbench", "serve", "--port", "0",
             "--data-root", str(other_root)],
            cwd=self.sandbox, capture_output=True, timeout=10,
        )
        self.assertNotEqual(attempt.returncode, 0)
        self.assertIn(b"workspace_not_empty", attempt.stderr)
        self.assertEqual({p.name: p.read_bytes() for p in other_root.iterdir()}, {"studio.sqlite3": b"keep"})

    def test_cli_work_appears_in_same_project_without_browser(self):
        def cli(*args, expected=0):
            process = subprocess.run(
                [sys.executable, "-X", "utf8", "-m", "art_workbench", "cli", "--port", self.url.rsplit(":", 1)[1], *args],
                cwd=self.sandbox, capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
            self.assertEqual(process.returncode, expected, process.stderr)
            return json.loads(process.stdout if expected == 0 else process.stderr)

        self.assertIn(CROP_METHOD, [m["id"] for m in cli("methods")["methods"]])
        project = self.project("共享入口", "shared-entrance-project")
        file = self.sandbox / "提灯原稿.png"
        file.write_bytes(FIXTURE.read_bytes())
        imported = cli("import-png", project, str(file), "--key", "shared-source-upload")
        base = imported["version"]["id"]
        args = ("crop", project, base, "20", "20", "393", "761", "--key", "shared-crop-identifier")
        work = cli(*args)["id"]
        self.assertEqual(cli(*args)["id"], work)
        version = self.eventual_ready(work)["version_id"]
        status, snapshot = self.request(f"/api/v2/projects/{project}/workbench")
        self.assertEqual(status, 200)
        self.assertEqual(snapshot["assets"][0]["versions"][1]["id"], version)
        adoption = cli("adopt", imported["asset_id"], version, "--expected-rev", "0")
        self.assertEqual(adoption["adoption_rev"], 1)
        stale = cli("adopt", imported["asset_id"], base, "--expected-rev", "0", expected=1)
        self.assertEqual(stale["error"]["code"], "adoption_changed")
        bundle = cli("export", project, version)
        path = self.sandbox / "已交付.zip"
        self.assertEqual(cli("download", bundle["id"], str(path))["sha256"], sha(path.read_bytes()))
        self.assertEqual(cli("download", bundle["id"], str(path), expected=1)["error"]["code"], "output_exists")

    def test_event_stream_uses_snapshot_cursor_and_same_public_events(self):
        project = self.project("增量事件", "event-project-key")
        imported = self.upload(project, "提灯.png", FIXTURE.read_bytes(), "event-import-key")[1]
        snapshot = self.request(f"/api/v2/projects/{project}/workbench")[1]
        cursor = snapshot["cursor"]
        opener = build_opener(ProxyHandler({}))
        path = ("/api/v2/events?project=" + project + "&epoch=" + cursor["store_epoch"]
                + "&after=" + str(cursor["seq"]))
        with opener.open(self.url + path, timeout=5) as stream:
            self.assertIn("text/event-stream", stream.headers["Content-Type"])
            status, reference = self.request(f"/api/v2/projects/{project}/references", method="POST",
                key="event-reference-key", body={"version_id": imported["version"]["id"], "purpose": "identity", "note": "原母版"})
            self.assertEqual(status, 200)
            lines = []
            for _ in range(12):
                line = stream.readline().decode("utf-8").strip()
                lines.append(line)
                if line.startswith("data: "):
                    event = json.loads(line[6:])
                    break
            else:
                self.fail("stream returned no public event")
            self.assertEqual(event["kind"], "reference.added")
            self.assertEqual(event["entity_id"], reference["id"])
            self.assertGreater(event["seq"], cursor["seq"])
            self.assertIn("id: " + cursor["store_epoch"] + ":" + str(event["seq"]), lines)
        incremental = self.request(f"/api/v2/projects/{project}/events?after={event['seq']}&epoch={cursor['store_epoch']}")[1]
        self.assertEqual(incremental["events"], [])

    def test_method_example_stays_in_trial_and_review_publish_is_explicit(self):
        project = self.project("正式项目", "method-project-key")
        status, trial = self.request("/api/v2/projects", method="POST", key="method-trial-key",
                                     body={"title": "局部合成练习", "kind": "experiment"})
        self.assertEqual(status, 201, trial)
        trial = trial["id"]
        body = {"example_id": "gem-local-mask"}
        method_id = "local.masked_composite@1"

        def experience(scope=None):
            _, catalog = self.request(f"/api/v2/projects/{scope}/methods" if scope else "/api/v2/methods")
            return next(m["experience"] for m in catalog["methods"] if m["id"] == method_id)

        self.assertEqual(experience()["examples"], experience()["examples"])
        self.assertEqual(self.request(f"/api/v2/projects/{project}/examples", method="POST",
                                      body=body, key="wrong-project-for-example")[0], 409)
        self.assertEqual(self.request(f"/api/v2/projects/{project}/workbench")[1]["assets"], [])

        path = f"/api/v2/projects/{trial}/examples"
        def launch(case):
            return self.request(path, method="POST", body=case, key="same-trial-example")
        status, work = launch(body)
        self.assertLess(status, 300, work)
        self.assertEqual(launch(body)[1]["id"], work["id"])
        self.assertEqual(launch({**body, "variant": "revision"})[0], 409)
        candidate = self.eventual_ready(work["id"])["version_id"]
        status, preview = self.request("/api/v2/examples/gem-local-mask/preview", raw=True)
        self.assertEqual((status, preview), self.request(f"/api/v2/versions/{candidate}/media", raw=True))
        self.assertEqual(self.request(f"/api/v2/projects/{trial}/budget")[1]["settled"], 0)

        path = f"/api/v2/work-orders/{work['id']}/notes"
        note = {"text": "保护区 RGBA 与底图一致，接缝需要检查。"}
        status, draft = self.request(path, method="POST", body=note, key="example-note-draft")
        self.assertLess(status, 300, draft)
        self.assertEqual(draft["result_version_id"], candidate)
        self.assertFalse(draft["verified"])
        self.assertNotIn("local_review", experience())
        _, reviewed = self.request(path, method="POST", key="example-note-publish",
                                   body={"publish": True, "rev": draft["rev"]})
        self.assertTrue(reviewed["verified"])
        self.assertEqual(experience(trial)["local_review"]["notes"], note["text"])
        self.assertNotIn("local_review", experience())
        self.assertNotIn("local_review", experience(project))


class InterruptedRender(unittest.TestCase):
    def test_new_attempt_claims_interrupted_work_and_old_attempt_cannot_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = prepare_root(Path(tmp) / "workspace")
            old = ArtService(Workspace(root))
            project = old.create_project("project-render-key", "恢复裁切")["id"]
            base = old.import_png(project, "import-render-key", "提灯.png", FIXTURE.read_bytes())["version"]["id"]
            work = old.crop(project, "crop-render-key", base, RECT)["id"]
            old_attempt = old.claim_crop()
            self.assertEqual(old.work(work)["state"], "running")
            current = ArtService(Workspace(root))
            with LocalWorker(current):
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and current.work(work)["state"] != "ready":
                    time.sleep(0.04)
            old.render_crop(old_attempt)
            self.assertEqual(current.work(work)["attempt"], 2)
            versions = current.workbench(project)["assets"][0]["versions"]
            self.assertEqual([(v["width"], v["height"]) for v in versions], [(433, 801), (393, 761)])


if __name__ == "__main__":
    unittest.main()
