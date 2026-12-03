"""Real preview/submit and typed checks on original image, frames and UI states."""
from io import BytesIO
import unittest

from PIL import Image

from . import test_deepening_boundaries as boundaries
from .errors import WorkbenchError
from .pipeline_project_cases import project_cases
from .production import Production
from .refinements import Refinements
from .service import version_for
from .workspace import serialize, sha


class RefineFlow(unittest.TestCase):
    setUp = boundaries.DeepeningBoundaries.setUp

    def make(self, key, method, base, params, refs=None):
        production = Production(self.service)
        result = production.submit(key, self.a, method, base, params, refs)
        production.run(production.claim())
        work = self.service.work(result["id"])
        self.assertEqual(work["state"], "ready", work.get("error"))
        return work

    def test_preview_fingerprint_and_exact_rgba_region(self):
        body = {"base_version_id": self.base["id"], "operation": "adjust",
                "scope": {"kind": "image", "region": {"x": 64, "y": 130, "width": 260, "height": 300}, "feather": 9},
                "settings": {"brightness": 1.4}}
        refine = Refinements(self.service)
        before = self.ws.read_blob(self.base["sha256"])
        preview = refine.preview("refine-lantern-preview", self.a, body)
        with self.ws.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], 0)
        with self.assertRaises(WorkbenchError) as err:
            refine.submit("refine-stale-preview", preview["id"], {"recipe_hash": preview["recipe_hash"],
                "recipe": {**body, "settings": {"brightness": 1.7}}})
        self.assertEqual(err.exception.code, "refinement_preview_stale")
        accepted = {"recipe_hash": preview["recipe_hash"], "recipe": body}
        receipt = refine.submit("refine-lantern-submit", preview["id"], accepted)
        self.assertEqual(refine.submit("refine-lantern-submit", preview["id"], accepted), receipt)
        production = Production(self.service)
        production.run(production.claim())
        work = self.service.work(receipt["id"])
        self.assertEqual(work["state"], "ready", work)
        self.assertEqual(work["scope"], body["scope"])
        after = self.service.version_media(work["version_id"])
        self.assertEqual(sha(after), sha(refine.media(preview["id"])))
        self.assertEqual(sha(self.service.version_media(self.base["id"])), self.base["sha256"])
        with Image.open(BytesIO(before)) as source, Image.open(BytesIO(after)) as candidate:
            self.assertEqual(source.size, candidate.size)
            self.assertNotEqual(source.crop((64, 130, 324, 430)).tobytes(), candidate.crop((64, 130, 324, 430)).tobytes())
            for box in ((0, 0, source.width, 130), (0, 430, source.width, source.height), (0, 130, 64, 430),
                        (324, 130, source.width, 430)):
                self.assertEqual(source.crop(box).tobytes(), candidate.crop(box).tobytes())

    def test_selected_frame_duration_keeps_pixels_other_frames_and_slot(self):
        base = self.base["id"]
        source = self.make("refine-original-sequence", "sequence.edit@1", base, {
            "frames": ["source", "copy2", "copy3", "copy4"], "durations_ms": [60, 100, 130, 200],
            "anchor": [50, 700], "events": [{"name": "hit", "frame": 2}],
        }, [{"version_id": base, "role": r} for r in ("copy2", "copy3", "copy4")])
        version = source["version_id"]
        with self.ws.transaction(write=True) as db:
            version_for(db, version, self.a)
            db.execute("INSERT INTO version_slots VALUES(?,?,?,?)", (version, self.base["asset_id"], "hit_north",
                       serialize({"action": "hit", "direction": "north"})))
        work = self.make("refine-sequence-range", "local.refine@1", version,
                         {"operation": "retime", "scope": {"kind": "frames", "first": 2, "last": 3},
                          "settings": {"duration_ms": 155}})
        with self.ws.transaction() as db:
            before, after = [db.execute("SELECT detail,files FROM version_metadata WHERE version_id=?", (v,)).fetchone()
                             for v in (version, work["version_id"])]
            from json import loads
            meta, old, new = loads(after["detail"]), loads(before["files"]), loads(after["files"])
            self.assertEqual([f["duration_ms"] for f in meta["frames"]], [60, 155, 155, 200])
            self.assertEqual(meta["events"][0]["time_ms"], 215)
            self.assertEqual(meta["anchor"], [50, 700])
            self.assertEqual(db.execute("SELECT slot FROM version_slots WHERE version_id=?", (work["version_id"],)).fetchone()[0],
                             "hit_north")
            for frame in meta["frames"]:
                self.assertEqual(old[frame["file"]], new[frame["file"]])

    def test_ui_focus_replacement_preserves_all_other_state_previews(self):
        case = project_cases()[1]
        step = next(s for s in case["steps"] if s["id"] == "hud")
        refs = [{"role": role, "version_id": self.service.import_png(self.a, "ui-source-" + role,
                role + ".png", case["inputs"][key])["version"]["id"]} for role, key in step["inputs"].items()]
        source = self.make("refine-original-hud", "ui.nine_slice@1", None, step["params"], refs)
        replaced = self.service.import_png(self.a, "ui-focus-replacement", "focus2.png", case["inputs"]["focus2"])["version"]
        candidate = self.make("refine-hud-focus", "local.refine@1", source["version_id"], {
            "operation": "replace", "scope": {"kind": "state", "state": "focus"}, "settings": {},
        }, [{"role": "edited", "version_id": replaced["id"]}])
        self.assertNotEqual(self.service.version_file(source["version_id"], "states/focus.png"),
                            self.service.version_file(candidate["version_id"], "states/focus.png"))
        for state in ("normal", "pressed", "disabled"):
            for name in [f"states/{state}.png", *(f"previews/{state}-{w}x{h}.png" for w, h in step["params"]["sizes"])]:
                self.assertEqual(self.service.version_file(source["version_id"], name),
                                 self.service.version_file(candidate["version_id"], name))
