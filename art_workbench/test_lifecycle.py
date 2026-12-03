"""Real file lifecycle checks with isolated legacy and modern workspaces."""
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from queue import Queue
from threading import Thread
import time
import unittest
from zipfile import ZipFile

from PIL import Image

from .errors import WorkbenchError
from .connections import Connections
from .legacy import LegacyArchive, LegacyImporter
from .lifecycle import Lifecycle, pack, unpack
from .service import ArtService
from .production import Production
from .workspace import DB_NAME, Workspace, new_id, prepare_root, serialize, sha, timestamp


def png(color=(10, 80, 120, 180), size=(32, 24)):
    with BytesIO() as output:
        Image.new("RGBA", size, color).save(output, format="PNG")
        return output.getvalue()


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.service = ArtService(Workspace(prepare_root(self.base / "工作区一")))
        self.life = Lifecycle(self.service)
        self.project = self.service.create_project("project-lifecycle-key", "旅人项目")["id"]
        self.original = png()
        self.imported = self.service.import_png(self.project, "import-lifecycle-key", "旅人.png", self.original)
        self.version = self.imported["version"]["id"]
        self.asset = self.imported["asset_id"]
        self.service.adopt(self.asset, "adopt-lifecycle-key", self.version, 0)

    def test_backup_recovers_originals_delivery_adoption_and_blocks_pending_work(self):
        bundle = self.service.deliver(self.project, "deliver-lifecycle-key", self.version)
        queued = self.service.crop(self.project, "crop-lifecycle-key", self.version,
                                   {"x": 2, "y": 2, "width": 25, "height": 18})["id"]
        self.assertTrue(self.life.preview_backup()["can_backup"])
        data = self.life.backup()
        self.assertTrue(self.life.preview_package(data)["valid"])
        target = self.base / "换位置后的工作区"
        result = self.life.restore(data, target)
        self.assertFalse(result["dispatch_resumed"])
        self.assertNotEqual(result["store_epoch"], self.service.workspace.epoch)
        restored = ArtService(Workspace(target))
        self.assertEqual(restored.version_media(self.version), self.original)
        snapshot = restored.workbench(self.project)
        self.assertEqual(snapshot["assets"][0]["adoption"]["version_id"], self.version)
        self.assertEqual(restored.delivery_zip(bundle["id"]), self.service.delivery_zip(bundle["id"]))
        self.assertEqual(restored.work(queued)["state"], "failed")
        self.assertIsNone(restored.claim_crop())
        self.assertEqual(len(Lifecycle(restored).pending_reconciliation()), 1)
        process = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-m", "art_workbench", "serve",
             "--data-root", str(target), "--port", "0"],
            cwd=Path(__file__).resolve().parent.parent, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", text=True, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            lines = Queue()
            Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
            self.assertTrue(lines.get(timeout=15).startswith("http://127.0.0.1:"))
            time.sleep(0.6)  # Give a recovered worker a chance to accidentally claim.
            self.assertEqual(restored.work(queued)["state"], "failed")
            self.assertEqual(restored.work(queued)["attempt"], 0)
        finally:
            process.terminate()
            process.communicate(timeout=10)
        with self.assertRaises(WorkbenchError) as error:
            self.life.restore(data, target)
        self.assertEqual(error.exception.code, "restore_target_not_empty")

    def test_bad_backup_or_missing_referenced_file_does_not_touch_target(self):
        data = self.life.backup()
        manifest, files = unpack(data)
        files.pop(next(name for name in files if name.startswith("blobs/")))
        missing = pack("workspace-backup", files, database_schema=manifest["database_schema"])
        target = self.base / "损坏恢复目标"
        with self.assertRaises(WorkbenchError) as error:
            self.life.restore(missing, target)
        self.assertEqual(error.exception.code, "incomplete_backup")
        self.assertFalse(target.exists())
        unknown = pack("workspace-backup", {DB_NAME: b"not a sqlite database"}, database_schema=999)
        with self.assertRaises(WorkbenchError) as error:
            self.life.restore(unknown, target)
        self.assertEqual(error.exception.code, "unsupported_database_schema")
        unknown = pack("workspace-backup", {DB_NAME: b"not a sqlite database"}, database_schema=1)
        with self.assertRaises(WorkbenchError) as error:
            self.life.restore(unknown, target)
        self.assertEqual(error.exception.code, "invalid_backup_database")
        with ZipFile(BytesIO(data)) as archive:
            values = {name: archive.read(name) for name in archive.namelist()}
        values[DB_NAME] += b"corrupt"
        with BytesIO() as out:
            with ZipFile(out, "w") as archive:
                for name, raw in values.items():
                    archive.writestr(name, raw)
            corrupted = out.getvalue()
        with self.assertRaises(WorkbenchError) as error:
            self.life.restore(corrupted, target)
        self.assertEqual(error.exception.code, "package_hash_mismatch")
        self.assertFalse(target.exists())

    def test_portable_project_remaps_relations_excludes_other_projects_and_is_idempotent(self):
        from .asset_management import update_asset
        update_asset(self.service, "project-portable-tags", self.asset,
                     {"expected_rev": 0, "tags": ["保留", "已审阅"]})
        with self.service.workspace.transaction(write=True) as db:
            db.execute("UPDATE project_metadata SET kind='experiment' WHERE project_id=?", (self.project,))
        other = self.service.create_project("other-project-lifecycle", "不可见的另一个项目")["id"]
        self.service.import_png(other, "other-png-lifecycle", "其它.png", png((20, 30, 40, 255)))
        work = self.service.crop(self.project, "project-crop-portable", self.version,
                                 {"x": 2, "y": 2, "width": 25, "height": 18})["id"]
        current = self.service.claim_crop()
        self.service.render_crop(current)
        v2 = self.service.work(work)["version_id"]
        with self.service.workspace.transaction(write=True) as db:
            # Message tree and explicit references are part of one portable project.
            if "conversations" in {row[0] for row in db.execute("SELECT name FROM sqlite_master")}:
                cid, mid = new_id("conversation"), new_id("message")
                now = timestamp()
                db.execute("INSERT INTO conversations VALUES(?,?,?,NULL,?,?)", (cid, self.project, "讨论", now, now))
                db.execute(
                    """INSERT INTO messages(id,conversation_id,parent_id,role,text,state,refs,created_at)
                       VALUES(?,?,NULL,'user','只改旅人','complete',?,?)""",
                    (mid, cid, serialize([{"version_id": self.version}]), now),
                )
                db.execute("UPDATE conversations SET head_id=? WHERE id=?", (mid, cid))
        source = self.life.export_project(self.project)
        manifest, files = unpack(source)
        content = json.loads(files["project.json"])
        self.assertEqual(len(content["tables"]["projects"]), 1)
        self.assertNotIn(other, files["project.json"].decode())
        destination = ArtService(Workspace(prepare_root(self.base / "迁入工作区")))
        receiver = Lifecycle(destination)
        imported = receiver.import_project("import-project-portable", source)
        again = receiver.import_project("another-import-key", source)
        self.assertEqual(imported["project_id"], again["project_id"])
        self.assertEqual(len(destination.projects()), 1)
        mapping = imported["id_map"]
        moved = destination.workbench(imported["project_id"])
        self.assertEqual(moved["project"]["kind"], "experiment")
        self.assertEqual(moved["assets"][0]["tags"], ["保留", "已审阅"])
        self.assertEqual(moved["assets"][0]["adoption"]["version_id"], mapping[self.version])
        self.assertEqual(moved["assets"][0]["versions"][1]["parent_id"], mapping[self.version])
        self.assertEqual(destination.version_media(mapping[v2]), self.service.version_media(v2))
        with destination.workspace.transaction() as db:
            if "messages" in content["tables"]:
                saved = db.execute("SELECT refs FROM messages").fetchone()[0]
                self.assertIn(mapping[self.version], saved)
                self.assertEqual(db.execute("SELECT head_id FROM conversations").fetchone()[0], mapping[mid])
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        reopened = self.life.restore(self.life.backup(), self.base / "项目元数据恢复")
        recovered = ArtService(Workspace(Path(reopened["data_root"]))).workbench(self.project)
        self.assertEqual(recovered["project"]["kind"], "experiment")
        self.assertEqual(recovered["assets"][0]["tags"], ["保留", "已审阅"])

    def test_cleanup_rechecks_new_reference_and_archive_does_not_delete(self):
        loose = self.service.workspace.put_blob(b"unregistered candidate")
        path = self.service.workspace.blob_path(loose)
        os.utime(path, (time.time() - 7200, time.time() - 7200))
        preview = self.life.cleanup_preview()
        self.assertIn(loose, [row["sha256"] for row in preview["candidates"]])
        # Another entrance creates a reference after the preview.
        with self.service.workspace.transaction(write=True) as db:
            db.execute(
                """INSERT INTO lifecycle_checkouts
                   (id,project_id,asset_id,base_version_id,adoption_rev,source_blob,state,created_at)
                   VALUES(?,?,?,?,?,?,'open',?)""",
                (new_id("checkout"), self.project, self.asset, self.version, 1, loose, timestamp()),
            )
        clean = self.life.cleanup("cleanup-protected-key", [loose])
        self.assertEqual(clean["moved"], [])
        self.assertEqual(clean["skipped"][0]["reason"], "referenced")
        self.assertTrue(path.is_file())
        orphan = self.service.workspace.put_blob(b"rebuildable orphan")
        orphan_path = self.service.workspace.blob_path(orphan)
        os.utime(orphan_path, (time.time() - 7200, time.time() - 7200))
        self.assertEqual(self.life.cleanup("cleanup-orphan-key", [orphan])["moved"], [orphan])
        self.assertFalse(orphan_path.exists())
        self.life.restore_trash("restore-orphan-key", orphan)
        self.assertEqual(self.service.workspace.read_blob(orphan), b"rebuildable orphan")
        self.assertEqual(self.life.purge("early-purge-key", [orphan], True)["deleted"], [])
        with self.assertRaises(WorkbenchError):
            self.life.purge("unconfirmed-purge-key", [orphan])
        with self.service.workspace.transaction(write=True) as db:
            db.execute("UPDATE lifecycle_trash SET expires_at=? WHERE digest=?", (time.time() - 1, orphan))
        self.assertEqual(self.life.purge_preview()["candidates"][0]["sha256"], orphan)
        self.assertEqual(self.life.purge("expired-purge-key", [orphan], True)["deleted"], [orphan])
        self.assertEqual(self.service.workspace.read_blob(orphan), b"rebuildable orphan")
        self.life.archive("archive-project-key", self.project)
        self.assertEqual(self.service.version_media(self.version), self.original)
        self.life.archive("unarchive-project-key", self.project, False)
        self.assertEqual(self.life.space()["archived_projects"], [])

    def test_checkout_checkin_detects_stale_adoption_and_preserves_original(self):
        first = self.life.checkout("first-checkout-key", self.version)
        manifest, files = unpack(self.life.checkout_package(first["checkout_id"]))
        self.assertEqual(files["source.png"], self.original)
        replacement = png((200, 80, 40, 180))
        checked = self.life.checkin("first-checkin-key", first["checkout_id"], replacement)
        again = self.life.checkin("first-checkin-key", first["checkout_id"], replacement)
        self.assertEqual(checked["version_id"], again["version_id"])
        self.assertEqual(self.service.version_media(self.version), self.original)
        self.assertEqual(self.service.version_media(checked["version_id"]), replacement)
        stale = self.life.checkout("stale-checkout-key", self.version)
        self.service.adopt(self.asset, "adopt-checkin-version", checked["version_id"], 1)
        with self.assertRaises(WorkbenchError) as error:
            self.life.checkin("stale-checkin-key", stale["checkout_id"], png((2, 3, 4, 255)))
        self.assertEqual(error.exception.code, "checkout_adoption_changed")
        with self.assertRaises(WorkbenchError) as error:
            self.life.checkin("wrong-checkin-key", stale["checkout_id"], self.life.checkout_package(first["checkout_id"]))
        self.assertEqual(error.exception.code, "checkout_identity_mismatch")

    def test_complete_editable_source_package_preserves_unchanged_files(self):
        files = {"primary.png": self.original, "source/reference.png": self.original,
                 "recipe.json": b'{"method":"test","params":{"brightness":1}}'}
        hashes = {name: self.service.workspace.put_blob(raw) for name, raw in files.items()}
        metadata = {"kind": "image", "primary_file": "primary.png", "source_recipe": "recipe.json"}
        with self.service.workspace.transaction(write=True) as db:
            db.execute(
                """INSERT INTO version_metadata VALUES(?,'image',?,?)
                   ON CONFLICT(version_id) DO UPDATE SET detail=excluded.detail, files=excluded.files""",
                (self.version, serialize(metadata), serialize(hashes)),
            )
        checkout = self.life.checkout("source-checkout-key", self.version)
        self.assertEqual(checkout["format"], "art-source-files")
        manifest, exported = unpack(self.life.checkout_package(checkout["checkout_id"]))
        edited = dict(exported)
        edited["files/primary.png"] = png((200, 10, 100, 180))
        detail = {k: v for k, v in manifest.items() if k not in ("files", "kind", "schema_version")}
        returned = pack("art-checkout", edited, **detail)
        result = self.life.checkin("source-checkin-key", checkout["checkout_id"], returned)
        with self.service.workspace.transaction() as db:
            version = db.execute("SELECT * FROM version_metadata WHERE version_id=?", (result["version_id"],)).fetchone()
            moved = json.loads(version["files"])
            self.assertEqual(moved["source/reference.png"], hashes["source/reference.png"])
            self.assertEqual(moved["recipe.json"], hashes["recipe.json"])
            self.assertNotEqual(moved["primary.png"], hashes["primary.png"])
        edited["files/recipe.json"] = b'{"method":"test","params":{"brightness":2}}'
        with self.assertRaises(WorkbenchError) as error:
            self.life.checkin("source-checkin-key", checkout["checkout_id"], pack("art-checkout", edited, **detail))
        self.assertEqual(error.exception.code, "command_changed")

    def test_receipt_response_blob_survives_backup_and_is_protected_from_cleanup(self):
        receipt = self.service.workspace.put_blob(b"original provider receipt")
        path = self.service.workspace.blob_path(receipt)
        os.utime(path, (time.time() - 7200, time.time() - 7200))
        with self.service.workspace.transaction(write=True) as db:
            db.execute(
                """INSERT INTO external_requests
                   (id,connection_id,connection_rev,operation,request_hash,client_key,state,approved,receipt,created_at,updated_at)
                   VALUES(?, 'unavailable-original-connection',1,'image.edit',?,'provider-client-key',
                          'submitting','{}',?,?,?)""",
                (new_id("external"), sha(b"request fingerprint"), serialize({"response_blob": receipt}),
                 timestamp(), timestamp()),
            )
        self.assertNotIn(receipt, [r["sha256"] for r in self.life.cleanup_preview()["candidates"]])
        target = self.base / "receipt-restored"
        self.life.restore(self.life.backup(), target)
        restored = Workspace(target)
        self.assertEqual(restored.read_blob(receipt), b"original provider receipt")
        with restored.transaction() as db:
            self.assertEqual(db.execute("SELECT state FROM external_requests").fetchone()[0], "acceptance_unknown")

    def test_restore_unused_prepared_request_releases_reservation_and_keeps_identity(self):
        Connections(self.service.workspace).save("restore-image-config", {
            "kind": "image", "name": "未派发服务", "model": "fixture", "base_url": "http://127.0.0.1:9/v1",
        })
        production = Production(self.service)
        work = production.submit("restore-prepared-work", self.project, "provider.generate@1", None,
                                 {"prompt": "准备但不派发"}, [])
        production.control("restore-prepared-approve", work["id"],
                           {"action": "approve", "proposal_hash": work["proposal_hash"]})
        with self.service.workspace.transaction() as db:
            original_request = dict(db.execute("SELECT * FROM external_requests WHERE work_id=?",
                                               (work["id"],)).fetchone())
        restored = self.life.restore(self.life.backup(), self.base / "unused-request-restore")
        destination = ArtService(Workspace(Path(restored["data_root"])))
        with destination.workspace.transaction() as db:
            self.assertEqual(db.execute("SELECT reserved,settled FROM project_limits").fetchone()[:], (0, 0))
            request = db.execute("SELECT * FROM external_requests").fetchone()
            self.assertEqual(request["id"], original_request["id"])
            self.assertEqual(request["state"], "cancelled")
            audit = db.execute("SELECT payload FROM lifecycle_reconciliation WHERE kind='external_requests'").fetchone()
            self.assertEqual(json.loads(audit[0])["state"], "prepared")
        self.assertIsNone(Production(destination).claim())
        imported_to = ArtService(Workspace(prepare_root(self.base / "unused-request-project")))
        receiver = Lifecycle(imported_to)
        result = receiver.import_project("unused-project-import", self.life.export_project(self.project))
        with receiver.workspace.transaction() as db:
            self.assertEqual(db.execute("SELECT reserved,settled FROM project_limits").fetchone()[:], (0, 0))
            self.assertEqual(db.execute("SELECT state FROM external_requests").fetchone()[0], "cancelled")
        self.assertFalse(result["dispatch_resumed"])


class LegacyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.old = self.base / "旧美术库"
        self.old.mkdir()
        self.png = png()
        (self.old / "upload-a.png").write_bytes(self.png)
        (self.old / "upload-b.png").write_bytes(png((200, 20, 30, 255)))
        folder = self.old / "asset_jobs" / "job-a"
        folder.mkdir(parents=True)
        (folder / "image.png").write_bytes(self.png)
        manifest = serialize({"kind": "image", "file": "image.png", "files": ["manifest.json", "image.png"]}).encode()
        (folder / "manifest.json").write_bytes(manifest)
        (self.old / "old-delivery.zip").write_bytes(b"old immutable zip bytes")
        with closing(sqlite3.connect(self.old / "studio.sqlite3")) as db, db:
            db.executescript("""
                CREATE TABLE art_conversations(id TEXT PRIMARY KEY,project_id TEXT,title TEXT,created REAL);
                CREATE TABLE art_messages(id TEXT PRIMARY KEY,conversation_id TEXT,task_id TEXT,role TEXT,text TEXT,attachments TEXT,created REAL);
                CREATE TABLE art_uploads(id TEXT PRIMARY KEY,conversation_id TEXT,name TEXT,kind TEXT,file TEXT,sha256 TEXT,bytes INTEGER,metadata TEXT,created REAL);
                CREATE TABLE tasks(id TEXT PRIMARY KEY,project_id TEXT,status TEXT,created REAL);
                CREATE TABLE artifacts(id TEXT PRIMARY KEY,task_id TEXT,kind TEXT,manifest TEXT,manifest_hash TEXT,usable INTEGER);
                CREATE TABLE art_results(id TEXT PRIMARY KEY,task_id TEXT,conversation_id TEXT,archive TEXT,archive_sha256 TEXT);
                CREATE TABLE art_reviews(id TEXT PRIMARY KEY,result_id TEXT,verdict TEXT,note TEXT);
                CREATE TABLE async_work(id TEXT PRIMARY KEY,task_id TEXT,status TEXT,request TEXT);
            """)
            db.executemany("INSERT INTO art_conversations VALUES(?,?,?,1)", [
                ("conv-a", "project-a", "我的旅人"), ("conv-b", "project-b", "另一份私有会话")])
            db.executemany("INSERT INTO art_uploads VALUES(?,?,?,'image',?,?,?,'{}',1)", [
                ("upload-a", "conv-a", "旅人.png", str(self.old / "upload-a.png"), sha(self.png), len(self.png)),
                ("upload-b", "conv-b", "私有.png", str(self.old / "upload-b.png"),
                 sha((self.old / "upload-b.png").read_bytes()), (self.old / "upload-b.png").stat().st_size)])
            db.execute("INSERT INTO tasks VALUES('task-a','project-a','running',1)")
            db.execute("INSERT INTO artifacts VALUES('artifact-a','task-a','image',?,?,1)",
                       (str(folder / "manifest.json"), sha(manifest)))
            db.execute("INSERT INTO art_messages VALUES('msg-a','conv-a','task-a','user','保留旅人',?,1)",
                       (serialize(["upload-a"]),))
            db.execute("INSERT INTO art_results VALUES('result-a','task-a','conv-a',?,?)",
                       (str(self.old / "old-delivery.zip"), sha((self.old / "old-delivery.zip").read_bytes())))
            db.execute("INSERT INTO art_reviews VALUES('review-a','result-a','accepted','原组审阅')")
            db.execute("INSERT INTO async_work VALUES('remote-a','task-a','running',?)",
                       (serialize({"api_key": "not-migrated-secret", "provider_job_id": "provider-original"}),))
        self.original_db = (self.old / "studio.sqlite3").read_bytes()
        self.service = ArtService(Workspace(prepare_root(self.base / "新工作区")))
        self.importer = LegacyImporter(self.service, self.old)

    def test_read_only_import_is_idempotent_scope_checked_and_keeps_history(self):
        preview = self.importer.preview()
        self.assertEqual(len(preview["conversations"]), 2)
        with self.assertRaises(WorkbenchError) as error:
            self.importer.import_selected("wrong-private-key", ["conv-a"], ["upload-b"])
        self.assertEqual(error.exception.code, "legacy_material_outside_scope")
        result = self.importer.import_selected("legacy-good-key", ["conv-a"], ["upload-a"], ["artifact-a"])
        pid = result["projects"][0]["project_id"]
        again = self.importer.import_selected("legacy-another-key", ["conv-a"], ["upload-a"], ["artifact-a"])
        self.assertEqual(again["projects"][0]["project_id"], pid)
        snapshot = self.service.workbench(pid)
        self.assertEqual(len(snapshot["assets"]), 2)
        self.assertTrue(all(asset["adoption"]["version_id"] is None for asset in snapshot["assets"]))
        history = self.importer.history("conv-a")
        kinds = {row["kind"] for row in history["records"]}
        self.assertTrue({"messages", "tasks", "art_reviews", "async_work"} <= kinds)
        self.assertNotIn("not-migrated-secret", serialize(history))
        self.assertIn("provider-original", serialize(history))
        self.assertEqual(self.importer.file("conv-a", "upload", "upload-a", "upload-a.png"), self.png)
        with self.assertRaises(WorkbenchError):
            self.importer.file("conv-a", "upload", "upload-b", "upload-b.png")
        self.assertEqual((self.old / "studio.sqlite3").read_bytes(), self.original_db)
        self.assertIsNone(self.service.claim_crop())
        self.assertEqual(len(Lifecycle(self.service).pending_reconciliation()), 2)
        receiver = Lifecycle(ArtService(Workspace(prepare_root(self.base / "旧档案迁出"))))
        packed = Lifecycle(self.service).export_project(pid)
        moved = receiver.import_project("legacy-portable-key", packed)
        with receiver.workspace.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM lifecycle_legacy_records").fetchone()[0],
                             len(history["records"]))
        self.assertEqual(len(receiver.service.workbench(moved["project_id"])["assets"]), 2)
        # The old drive is no longer needed to read imported and moved archives.
        source_id = LegacyArchive.scopes(receiver.service, moved["project_id"])[0]["source_id"]
        archive = LegacyArchive(receiver.service, source_id)
        self.assertEqual(archive.file("conv-a", "upload", "upload-a", "upload-a.png"), self.png)
        self.assertEqual(len(archive.history("conv-a")["records"]), len(history["records"]))

    def test_missing_source_and_old_schema_do_not_create_a_partial_project(self):
        (self.old / "upload-a.png").unlink()
        self.assertEqual(self.importer.preview()["conversations"][0]["uploads"][0]["issue"], "legacy_file_missing")
        with self.assertRaises(WorkbenchError) as error:
            self.importer.import_selected("missing-original-key", ["conv-a"], ["upload-a"])
        self.assertEqual(error.exception.code, "legacy_material_incomplete")
        self.assertEqual(self.service.projects(), [])
        older = self.base / "unsupported-old"
        older.mkdir()
        with closing(sqlite3.connect(older / "studio.sqlite3")) as db, db:
            db.execute("CREATE TABLE projects(id TEXT)")
        with self.assertRaises(WorkbenchError) as error:
            LegacyImporter(self.service, older).preview()
        self.assertEqual(error.exception.code, "legacy_schema_unavailable")


if __name__ == "__main__":
    unittest.main()
