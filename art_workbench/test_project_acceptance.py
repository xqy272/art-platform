"""Two supplied-art projects through real services, immutable export and restore."""
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from .lifecycle import Lifecycle
from .pipeline_common import PipelineResult
from .pipeline_project_cases import combined_project, project_cases
from .production import Production
from .service import ArtService
from .test_pipeline_media import godot_executable
from .test_pipeline_project_cases import verify_combined_project
from .workspace import Workspace, prepare_root, sha


class ServiceProjectAcceptance(unittest.TestCase):
    def test_supplied_projects_produce_revise_deliver_restore_and_load_in_one_scene(self):
        for case in project_cases():
            with self.subTest(case=case["id"]), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                service = ArtService(Workspace(prepare_root(root / "workspace")))
                production = Production(service)
                project = service.create_project(case["id"] + ":project", case["name"])["id"]
                versions = {}
                for key, data in case["inputs"].items():
                    imported = service.import_png(project, "input-" + sha(key.encode())[:40], key + ".png", data)
                    versions[key] = imported["version"]["id"]
                work_ids, snapshots, results = {}, {}, {}
                for step in case["steps"]:
                    refs = [{"version_id": versions[source], "role": role} for role, source in step["inputs"].items()]
                    base = versions.get(step.get("base"))
                    params = step["params"]
                    work = production.submit("step-" + step["id"], project, step["method"], base, params, refs)
                    claimed = production.claim()
                    self.assertEqual(claimed["id"], work["id"])
                    production.run(claimed)
                    state = service.work(work["id"])
                    self.assertEqual(state["state"], "ready", (step["id"], state.get("error")))
                    versions[step["id"]] = state["version_id"]
                    work_ids[step["id"]] = work["id"]
                    snapshot = service.workbench(project)
                    version = next(v for a in snapshot["assets"] for v in a["versions"] if v["id"] == state["version_id"])
                    snapshots[step["id"]] = version
                    results[step["id"]] = PipelineResult(
                        files={f["name"]: service.workspace.read_blob(f["sha256"]) for f in version["files"]},
                        metadata=version["manifest"],
                    )
                    if not base:
                        asset = version["asset_id"]
                        service.adopt(asset, "adopt-" + step["id"], version["id"], 0)

                # Later iterations change only a requested action, layer and UI state.
                for base_id, revision_id in (("actor", "actor2"), ("background", "background2"), ("hud", "hud2")):
                    original = snapshots[base_id]
                    revision = snapshots[revision_id]
                    self.assertEqual(original["asset_id"], revision["asset_id"])
                    self.assertEqual(service.version_media(original["id"]), results[base_id].files["primary.png"])
                    service.adopt(original["asset_id"], "adopt-revision-" + revision_id, revision["id"], 1)
                unchanged = results["actor"].metadata.get("clips", [])
                changed = results["actor2"].metadata.get("clips", [])
                old_clips = {item["id"]: item for item in unchanged}
                new_clips = {item["id"]: item for item in changed}
                for clip_id, clip in old_clips.items():
                    if clip_id.startswith("jump") or clip_id == "interact_north":
                        continue
                    for frame in clip.get("frames", []):
                        self.assertEqual(results["actor"].files[frame["file"]], results["actor2"].files[frame["file"]])

                bundle = service.deliver(project, "fixed-project-actor", versions["actor2"])
                frozen = service.delivery_zip(bundle["id"])
                with ZipFile(BytesIO(frozen)) as archive:
                    manifest = json.loads(archive.read("manifest.json"))
                    self.assertEqual(manifest["version_id"], versions["actor2"])
                    for file in manifest["files"]:
                        self.assertEqual(sha(archive.read(file["path"])), file["sha256"])
                before = service.workbench(project)
                lifecycle = Lifecycle(service)
                portable = lifecycle.export_project(project)
                imported_service = ArtService(Workspace(prepare_root(root / "portable")))
                moved = Lifecycle(imported_service).import_project("moved-project-import", portable)
                self.assertEqual(len(imported_service.workbench(moved["project_id"])["assets"]), len(before["assets"]))
                backup = lifecycle.backup()
                lifecycle.restore(backup, root / "restored")
                restored = ArtService(Workspace(root / "restored"))
                self.assertNotEqual(service.workspace.epoch, restored.workspace.epoch)
                after = restored.workbench(project)
                self.assertEqual([(a["id"], a["adoption"]) for a in before["assets"]],
                                 [(a["id"], a["adoption"]) for a in after["assets"]])
                self.assertEqual(restored.delivery_zip(bundle["id"]), frozen)
                package = combined_project(case, results)
                exe = godot_executable()
                if exe:
                    self.assertIn("LOCAL_FIXTURE_PASS", verify_combined_project(package, exe))


if __name__ == "__main__":
    unittest.main()
