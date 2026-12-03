from pathlib import Path
import tempfile
import unittest

from .asset_management import update_asset
from .errors import WorkbenchError
from .pipeline_project_cases import project_cases
from .production import Production
from .service import ArtService
from .workspace import Workspace, prepare_root


class AssetManagement(unittest.TestCase):
    def test_metadata_trash_restore_and_protected_adoption(self):
        with tempfile.TemporaryDirectory() as temp:
            service = ArtService(Workspace(prepare_root(Path(temp))))
            project = service.create_project("asset-project-key", "作品管理")["id"]
            fixture = Path(__file__).with_name("data") / "samples" / "lantern.png"
            imported = service.import_png(project, "asset-import-key", "提灯.png", fixture.read_bytes())
            asset, version = imported["asset_id"], imported["version"]["id"]
            update_asset(service, "rename-tag-key", asset, {"name": "铜灯", "tags": ["夜晚", "道具"], "expected_rev": 0})
            self.assertEqual(service.workbench(project)["assets"][0]["tags"], ["夜晚", "道具"])
            with self.assertRaises(WorkbenchError) as stale:
                update_asset(service, "stale-metadata-key", asset, {"name": "过期", "expected_rev": 0})
            self.assertEqual(stale.exception.code, "asset_changed")
            update_asset(service, "trash-metadata-key", asset, {"trashed": True, "expected_rev": 1}, trash=True)
            self.assertFalse(service.workbench(project)["assets"])
            self.assertEqual(service.version_media(version), fixture.read_bytes())
            update_asset(service, "restore-metadata-key", asset, {"trashed": False, "expected_rev": 2}, trash=True)
            service.adopt(asset, "adopt-protection-key", version, 0)
            with self.assertRaises(WorkbenchError) as protected:
                update_asset(service, "trash-protected-key", asset, {"trashed": True, "expected_rev": 3}, trash=True)
            self.assertEqual(protected.exception.code, "asset_referenced")

    def test_character_slots_preserve_unmodified_versions_and_independent_adoption(self):
        case = project_cases()[0]
        with tempfile.TemporaryDirectory() as temp:
            service = ArtService(Workspace(prepare_root(Path(temp))))
            production = Production(service)
            project = service.create_project("slots-project-key", "角色动作")["id"]
            versions = {}
            needed = set(source for step in case["steps"] if step["id"] in ("actor", "actor2") for source in step["inputs"].values())
            for index, name in enumerate(sorted(needed)):
                versions[name] = service.import_png(project, "slot-input-" + str(index), name + ".png", case["inputs"][name])["version"]["id"]
            before = None
            for step in (s for s in case["steps"] if s["id"] in ("actor", "actor2")):
                work = production.submit("slot-work-" + step["id"], project, step["method"], versions.get(step.get("base")),
                                         step["params"], [{"role": role, "version_id": versions[source]} for role, source in step["inputs"].items()])
                production.run(production.claim())
                current = service.work(work["id"])
                self.assertEqual(current["state"], "ready", current)
                versions[step["id"]] = current["version_id"]
                snapshot = service.workbench(project)
                slots = {asset["slot"]: asset for asset in snapshot["assets"] if asset.get("slot")}
                if before is None:
                    before = slots
                    for name, asset in slots.items():
                        service.adopt(asset["id"], "slot-adopt-" + name, asset["versions"][-1]["id"], 0)
                else:
                    for name, asset in slots.items():
                        expected = 2 if name == "jump_right" else 1
                        self.assertEqual(len(asset["versions"]), expected, name)
                        self.assertEqual(asset["adoption"]["version_id"], before[name]["versions"][0]["id"])
                    jump = slots["jump_right"]
                    service.adopt(jump["id"], "adopt-jump-revision", jump["versions"][-1]["id"], 1)
                    other = slots["run_right"]
                    self.assertEqual(other["adoption"]["adoption_rev"], 1)


if __name__ == "__main__":
    unittest.main()
