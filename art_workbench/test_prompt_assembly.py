"""Package rollback, CJK scope, required-budget blocking and real outbound manifests."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
import time
from unittest.mock import patch

from . import test_deepening_boundaries as boundaries
from .connections import Connections
from .errors import WorkbenchError
from .knowledge import save_note, publish_note
from .lifecycle import Lifecycle, pack, unpack
from .method_packs import MethodPacks, shipped
from .prompt_assembly import Assembly
from .service import ArtService
from .workspace import Workspace, prepare_root, serialize


class PromptAssembly(unittest.TestCase):
    setUp = boundaries.DeepeningBoundaries.setUp

    def test_short_cjk_queries_and_project_cases_are_scoped(self):
        packs = MethodPacks(self.service)
        labelled = {
            "local.crop@1": ["裁", "切", "裁切", "构图", "提灯", "尺寸", "v2", "393", "原图", "像素"],
            "local.masked_composite@1": ["精修", "硬保留", "蒙版", "遮罩", "光", "发光", "尺寸", "RG", "RGBA", "蒙版"],
            "sequence.edit@1": ["动", "动作", "行走", "走路", "时序", "帧", "v2", "身份", "改速", "选帧"],
            "terrain.autotile@1": ["地", "地形", "地块", "边角", "地图", "邻接", "wang", "四边", "地形", "规则"],
            "ui.nine_slice@1": ["九", "九宫", "九宫格", "聚焦", "状态", "长文本", "UI", "对比度", "交互", "图像"],
        }
        # Freeze only labels present in the searchable title, tags or summary;
        # do not silently count unsupported terms as passed recall.
        measurements = []
        latencies = []
        for method, queries in labelled.items():
            for query in queries:
                started = time.perf_counter()
                matched = packs.search(self.a, query)["matches"]
                latencies.append((time.perf_counter() - started) * 1000)
                measurements.append({"query": query, "expected": method,
                                     "hit": method in {item["method"] for item in matched}})
                self.assertFalse(any(item["project_scope"] not in ("", self.a) for item in matched))
        # Weak terms are deliberately part of the denominator.
        self.assertEqual(len(measurements), 50)
        self.assertGreaterEqual(sum(m["hit"] for m in measurements), 40, measurements)
        print(serialize({"knowledge_queries": 50, "recall_at_5": sum(m["hit"] for m in measurements) / 50,
                         "p95_ms": round(sorted(latencies)[47], 3),
                         "misses": [m for m in measurements if not m["hit"]]}))
        work = self.service.crop(self.a, "assembly-note-work", self.base["id"], boundaries.RECT)
        self.service.render_crop(self.service.claim_crop())
        note = save_note(self.service, "assembly-note", work["id"], "私有走路灯光失败标记")
        self.assertFalse(packs.search(self.a, "私有")["matches"])
        publish_note(self.service, "assembly-note-publish", work["id"], note["rev"])
        self.assertEqual(packs.search(self.a, "私有")["matches"][0]["work_id"], work["id"])
        self.assertFalse(packs.search(self.b, "私有")["matches"])
        self.assertFalse(packs.search(None, "私有")["matches"])

    def test_package_version_default_and_rollback_preserve_old_work(self):
        packs = MethodPacks(self.service)
        first = self.service.crop(self.a, "assembly-first-crop", self.base["id"], boundaries.RECT)
        self.service.render_crop(self.service.claim_crop())
        old = self.service.work(first["id"])["context"]["method_pack"]
        modified = deepcopy(next(p for p in shipped() if p["method"] == "local.crop@1"))
        modified.update(id="project.crop", version="2.0.0")
        modified["phases"]["review"] += ["项目专用边界检查"]
        modified["validation"] = [{"work_id": first["id"], "kind": "local_fixture"}]
        published = packs.publish("assembly-pack-publish", self.a, modified)
        with self.assertRaises(WorkbenchError):
            packs.publish("assembly-pack-overwrite", self.a, modified)
        self.assertEqual(packs.selected(self.a, "local.crop@1"), old)
        packs.set_default("assembly-pack-default", self.a, {"pack_id": published["id"], "version": "2.0.0", "expected_rev": 0})
        second = self.service.crop(self.a, "assembly-second-crop", self.base["id"], boundaries.RECT)
        self.assertEqual(self.service.work(second["id"])["context"]["method_pack"]["version"], "2.0.0")
        packs.set_default("assembly-pack-rollback", self.a, {"pack_id": old["pack_id"], "version": old["version"], "expected_rev": 1})
        self.assertEqual(self.service.work(first["id"])["context"]["method_pack"], old)
        packs.retire("assembly-pack-retire", self.a, {"pack_id": "project.crop", "version": "2.0.0", "reason": "回退试验"})
        self.assertEqual(packs.get(self.a, "project.crop", "2.0.0", "review")["lifecycle"], "deprecated")
        self.assertFalse(packs.search(self.b, "项目专用")["matches"])
        self.assertNotIn("execute", packs.get(self.a, old["pack_id"], old["version"], "review"))
        restored = Lifecycle(self.service).restore(Lifecycle(self.service).backup(), self.ws.root.parent / "pack-restored")
        recovered = ArtService(Workspace(prepare_root(Path(restored["data_root"]))))
        self.assertEqual(recovered.work(first["id"])["context"]["method_pack"]["blob"], old["blob"])

    def test_required_prompt_overflow_never_calls_model_and_stays_blocked_on_retry(self):
        Connections(self.ws).save("assembly-tiny-window", {"kind": "chat", "name": "small", "model": "fixture",
            "base_url": "http://127.0.0.1:9", "defaults": {"context_tokens": 4096, "output_tokens": 1000}})
        conv = self.collab.create("assembly-budget-conversation", self.a, "必需保护项")["id"]
        sent = self.collab.send("assembly-budget-send", conv, {
            "text": "只给意见，保留每个条件：" + "保护灯光和轮廓" * 1000, "entry_action": "send"})
        with patch.object(Connections, "http", side_effect=AssertionError("must not call provider")):
            self.runtime.run(self.runtime.claim())
            self.collab.control("assembly-budget-retry", sent["turn_id"], "resume")
            self.runtime.run(self.runtime.claim())
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM external_requests").fetchone()[0], 0)
            row = db.execute("SELECT id FROM prompt_assemblies").fetchone()
        manifest = Assembly(self.service).inspect(row["id"])
        self.assertFalse(manifest["budget"]["required_inputs_fit"])
        self.assertEqual(manifest["outbound"]["status"], "blocked")
        self.assertEqual(manifest["outbound"]["media_sent"], [])

    def test_project_transfer_keeps_stage_identity_reindexes_notes_and_rejects_foreign_scope(self):
        packs = MethodPacks(self.service)
        work = self.service.crop(self.a, "portable-pack-crop", self.base["id"], boundaries.RECT)
        self.service.render_crop(self.service.claim_crop())
        note = save_note(self.service, "portable-pack-note", work["id"], "移交专用风格检查词")
        publish_note(self.service, "portable-pack-note-release", work["id"], note["rev"])
        package = deepcopy(next(p for p in shipped() if p["method"] == "local.crop@1"))
        package.update(id="transfer.crop", version="2.0.0", tags=["移交专用裁切词"])
        package["validation"] = [{"work_id": work["id"], "kind": "local_fixture"}]
        published = packs.publish("portable-stage-release", self.a, package)
        packs.set_default("portable-stage-default", self.a,
                          {"pack_id": package["id"], "version": "2.0.0", "expected_rev": 0})
        life = Lifecycle(self.service)
        raw = life.export_project(self.a)
        imported = life.import_project("portable-stage-import", raw, "带阶段包的迁移")
        project = imported["project_id"]
        self.assertEqual(packs.selected(project, "local.crop@1")["pack_id"], "transfer.crop")
        self.assertEqual(packs.get(project, "transfer.crop", "2.0.0")["sha256"], published["sha256"])
        self.assertTrue(packs.search(project, "移交专用裁切词")["matches"])
        found = packs.search(project, "移交专用风格检查词")["matches"]
        self.assertEqual(found[0]["method"], "local.crop@1")
        self.assertEqual(found[0]["work_id"], imported["id_map"][work["id"]])
        self.assertFalse(packs.search(self.b, "移交专用风格检查词")["matches"])
        self.assertEqual(packs.search(self.a, "移交专用风格检查词")["matches"][0]["work_id"], work["id"])
        self.assertTrue(life.import_project("portable-stage-repeat", raw)["already_imported"])
        _, files = unpack(raw)
        content = json.loads(files["project.json"])
        for scope in ("", self.b):
            content["tables"]["method_packages"][0]["project_scope"] = scope
            files["project.json"] = serialize(content).encode()
            forged = pack("art-project", files)
            with self.assertRaises(WorkbenchError) as error:
                life.import_project("portable-forged-scope-" + (scope or "global"), forged)
            self.assertEqual(error.exception.code, "mixed_project_package")

    def test_outbound_manifest_preserves_exact_payload_and_processed_image_hash(self):
        Connections(self.ws).save("assembly-connection", {"kind": "chat", "name": "fixture", "model": "fixture",
            "base_url": "http://127.0.0.1:9", "api_key": "SECRET_MUST_NEVER_BE_ASSEMBLED"})
        conv = self.collab.create("assembly-conversation", self.a, "实际送达")["id"]
        sent = self.collab.send("assembly-send", conv, {"text": "只给意见", "entry_action": "send",
                                                      "refs": [{"version_id": self.base["id"], "purpose": "composition"}]})
        captured = []
        def transport(_, config, method, path, body, **kwargs):
            captured.append(deepcopy(body))
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "先看构图"}]}]}
        with patch.object(Connections, "http", transport):
            self.runtime.run(self.runtime.claim())
        with self.ws.transaction() as db:
            row = db.execute("SELECT * FROM prompt_assemblies WHERE turn_id=?", (sent["turn_id"],)).fetchone()
            step = db.execute("SELECT assembly_id FROM agent_steps WHERE turn_id=?", (sent["turn_id"],)).fetchone()
        manifest = Assembly(self.service).inspect(row["id"])
        self.assertEqual(row["id"], step["assembly_id"])
        self.assertEqual(json.loads(self.ws.read_blob(row["payload_blob"])), captured[0])
        self.assertNotIn("SECRET_MUST", serialize(manifest))
        image = manifest["outbound"]["media_sent"][0]
        self.assertIn("构图", image["reference_description"])
        self.assertIn(self.base["id"], image["reference_description"])
        self.assertLessEqual(max(image["width"], image["height"]), 1024)
