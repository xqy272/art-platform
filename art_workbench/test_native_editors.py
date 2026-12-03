"""Opt-in round trips through the editors' own readers and writers."""
from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from PIL import Image, ImageOps

from .errors import WorkbenchError
from .lifecycle import Lifecycle, pack, unpack
from .pipeline_common import png
from .production import Production
from .service import ArtService
from .workspace import Workspace, prepare_root


def installed(name):
    return bool(os.environ.get(name)) and Path(os.environ[name]).is_file()


class NativeEditorReturn(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="art-editor-roundtrip-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.service = ArtService(Workspace(prepare_root(self.root / "workspace")))
        self.lifecycle = Lifecycle(self.service)
        self.production = Production(self.service)
        self.project = self.service.create_project("native-editor-project", "原生编辑往返")["id"]

    def setup_checkout(self, method, params, files):
        refs = [{"role": key, "version_id": self.service.import_png(self.project, f"native-input-{key}",
                key + ".png", data)["version"]["id"]} for key, data in files.items()]
        work = self.production.submit("native-export-work", self.project, method, None, params, refs)
        self.production.run(self.production.claim())
        state = self.service.work(work["id"])
        self.assertEqual(state["state"], "ready", state.get("error"))
        base = state["version_id"]
        asset = self.version(base)["asset_id"]
        self.service.adopt(asset, "adopt-editor-source", base, 0)
        checkout = self.lifecycle.checkout("native-checkout", base)
        folder = self.root / "editable"
        _, contents = unpack(self.lifecycle.checkout_package(checkout["checkout_id"]))
        for name, data in contents.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return checkout, folder / "files"

    def version(self, identifier):
        return next(v for a in self.service.workbench(self.project)["assets"]
                    for v in a["versions"] if v["id"] == identifier)

    def editor(self, binary, *args):
        process = subprocess.run([os.environ[binary], *map(str, args)], cwd=self.root, timeout=30,
                                 capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        self.assertEqual(process.returncode, 0, (process.stderr + process.stdout).decode(errors="replace"))

    def checkin(self, checkout, returned):
        path = checkout["checkout_id"]
        original = checkout["base_version_id"]
        before = self.service.version_media(original)
        with self.assertRaises(WorkbenchError) as error:
            self.lifecycle.checkin("accidentally-flattened", path, before)
        self.assertEqual(error.exception.code, "checkout_source_required")
        response = self.lifecycle.checkin("native-return-key", path, returned)
        version = self.version(response["version_id"])
        asset = next(a for a in self.service.workbench(self.project)["assets"] if a["id"] == version["asset_id"])
        self.assertEqual(version["parent_id"], original)
        self.assertEqual(asset["adoption"]["version_id"], original)
        self.assertEqual(self.service.version_media(original), before)
        self.assertNotEqual(self.service.version_media(version["id"]), before)
        self.assertEqual(version["manifest"]["external_roundtrip"]["validated"], "native_source_recompiled")
        self.assertEqual(self.lifecycle.checkin("native-return-retry", path, returned)["version_id"], version["id"])
        return version

    @unittest.skipUnless(installed("ART_WORKBENCH_LIBRESPRITE"), "Set ART_WORKBENCH_LIBRESPRITE to the editor executable")
    def test_libresprite_scales_layered_source_and_resaved_candidate_retains_tags(self):
        checkout, folder = self.setup_checkout("source.aseprite_export@1", {
            "width": 12, "height": 12, "layers": [{"name": "Body"}, {"name": "Lantern"}],
            "frames": [{"duration_ms": delay, "cels": [{"layer": 0, "input": "body", "x": 2, "y": 2},
                         {"layer": 1, "input": "lamp", "x": 3+i, "y": 4}]} for i, delay in enumerate((80, 140))],
            "tags": [{"name": "idle", "from": 0, "to": 1}],
        }, {"body": png(Image.new("RGBA", (6, 8), "#48679A")), "lamp": png(Image.new("RGBA", (4, 4), "#E8B639"))})
        output = folder / "altered.ase"
        original = folder / "editable.aseprite"
        self.editor("ART_WORKBENCH_LIBRESPRITE", "-b", original, "--scale", "2", "--save-as", output)
        raw = output.read_bytes()
        version = self.checkin(checkout, raw)
        self.assertEqual((version["width"], version["height"]), (24, 24))
        spec = version["manifest"]["aseprite"]
        self.assertEqual([item["name"] for item in spec["layers"]], ["Body", "Lantern"])
        self.assertEqual([item["name"] for item in spec["tags"]], ["idle"])
        self.assertEqual([item["duration_ms"] for item in spec["frames"]], [80, 140])
        self.assertEqual(self.service.version_file(version["id"], "editable.aseprite"), raw)

    @unittest.skipUnless(installed("ART_WORKBENCH_LIBRESPRITE"), "Set ART_WORKBENCH_LIBRESPRITE to the editor executable")
    def test_native_tag_projection_matches_libresprite_rgba_and_pivot(self):
        checkout, folder = self.setup_checkout("source.aseprite_export@1", {
            "width": 12, "height": 12, "layers": [{"name": "Body"}],
            "frames": [{"duration_ms": delay, "cels": [{"layer": 0, "input": "body", "x": 1 + i, "y": 2}]}
                       for i, delay in enumerate((70, 130, 60, 90, 160))],
            "tags": [{"name": "idle", "from": 0, "to": 1}, {"name": "attack", "from": 2, "to": 4},
                     {"name": "swing", "from": 2, "to": 4, "direction": 2, "repeat": 2},
                     {"name": "freeze", "from": 4, "to": 4, "direction": 3, "repeat": 1}],
            "slices": [{"name": "pivot", "keys": [{"frame": 0, "bounds": [1, 2, 10, 9], "pivot": [4, 7]},
                       {"frame": 4, "bounds": [1, 2, 10, 9], "pivot": [6, 8]}]}],
        }, {"body": png(Image.new("RGBA", (5, 7), "#DE9814"))})
        source = folder / "editable.aseprite"
        output = folder / "attack.png"
        self.editor("ART_WORKBENCH_LIBRESPRITE", "-b", "--frame-tag", "attack", source, "--sheet-type", "horizontal", "--sheet", output)
        manifest = self.version(checkout["base_version_id"])["manifest"]
        idle, attack, swing, freeze = manifest["native_clips"]
        self.assertEqual(attack["source_indices"], [2, 3, 4])
        self.assertEqual([f["duration_ms"] for f in attack["frames"]], [60, 90, 160])
        self.assertEqual([f["anchor"] for f in attack["frames"]], [[5, 9], [5, 9], [7, 10]])
        self.assertEqual(swing["source_indices"], [2, 3, 4, 3])
        self.assertEqual(swing["repeat"], 2)
        self.assertEqual(freeze["source_indices"], [4])
        self.assertEqual(freeze["playback"], "single")
        with Image.open(output) as sheet:
            self.assertEqual(sheet.size, (36, 12))
            for i, frame in enumerate(attack["frames"]):
                with Image.open(BytesIO(self.service.version_file(checkout["base_version_id"], frame["file"]))) as actual:
                    self.assertEqual(sheet.crop((12*i, 0, 12*(i+1), 12)).convert("RGBA").tobytes(), actual.convert("RGBA").tobytes())

    @unittest.skipUnless(installed("ART_WORKBENCH_TILED"), "Set ART_WORKBENCH_TILED to the editor executable")
    def test_tiled_reopens_and_resaves_edited_map_preserving_atlas_and_collision(self):
        atlas = Image.new("RGBA", (16, 8), "#6EAD60")
        atlas.paste("#B96A68", box=(8, 0, 16, 8))
        atlas = png(atlas)
        checkout, folder = self.setup_checkout("terrain.map@1", {
            "tile_width": 8, "tile_height": 8, "grid": [[0, 1], [0, 1]],
            "collision_polygons": {"1": [[0, 8], [8, 0], [8, 8]]},
            "edges": {"0": [0, 0, 0, 0], "1": [0, 0, 0, 0]},
            "overlays": [{"id": "decor", "grid": [[-1, -1], [-1, 0]]}],
            "objects": [{"name": "entrance", "role": "spawn", "x": 8, "y": 8}],
        }, {"source": atlas})
        initial = folder / "tiled/map.tmj"
        map_data = json.loads(initial.read_bytes())
        map_data["layers"][0]["data"][0] = 2
        initial.write_text(json.dumps(map_data), encoding="utf-8")
        output = initial.with_name("altered.tmj")
        terrain = initial.with_name("terrain.tsj")
        tileset = json.loads(terrain.read_bytes())
        tileset["wangsets"] = [{"name": "坡边", "type": "mixed", "tile": -1,
                               "colors": [{"name": "林地", "color": "#82a46e", "tile": 0, "probability": 1}],
                               "wangtiles": [{"tileid": 0, "wangid": [1] * 8}, {"tileid": 1, "wangid": [1] * 8}]}]
        terrain.write_text(json.dumps(tileset, ensure_ascii=False), encoding="utf-8")
        self.editor("ART_WORKBENCH_TILED", "--export-map", "json", initial, output)
        raw = output.read_bytes()
        manifest, signed = unpack(self.lifecycle.checkout_package(checkout["checkout_id"]))
        edited = {**signed, "files/tiled/map.tmj": raw, "files/tiled/terrain.tsj": terrain.read_bytes()}
        payload = pack(manifest["kind"], edited, **{k: v for k, v in manifest.items() if k not in ("kind", "files", "schema_version")})
        version = self.checkin(checkout, payload)
        meta = version["manifest"]
        self.assertEqual(meta["grid"], [[1, 1], [0, 1]])
        self.assertEqual(meta["tiled_source_layers"], ["terrain", "decor"])
        self.assertEqual(meta["collision_polygons"]["1"], [[0, 8], [8, 0], [8, 8]])
        self.assertEqual(meta["edge_rules"], {"0": [0, 0, 0, 0], "1": [0, 0, 0, 0]})
        self.assertEqual(meta["map_objects"][0]["name"], "entrance")
        self.assertEqual(meta["wang_projection"]["runtime_status"], "projected")
        self.assertEqual(self.service.version_file(version["id"], "editable-tiled/tiles.png"), atlas)
        with Image.open(BytesIO(self.service.version_media(version["id"]))) as candidate:
            self.assertEqual(candidate.getpixel((0, 0)), (185, 106, 104, 255))

    @unittest.skipUnless(installed("ART_WORKBENCH_EFFEKSEER"), "Set ART_WORKBENCH_EFFEKSEER to pinned editor executable")
    def test_effekseer_editor_resave_texture_revision_and_native_recompile(self):
        checkout, folder = self.setup_checkout("vfx.effekseer@1", {
            "width": 64, "height": 64, "fps": 18,
            "stages": [{"id": "impact", "preset": "hit.spark", "duration_ms": 400, "source_duration_ms": 400}],
        }, {})
        native_path = folder / "effekseer/Effects/ef_parts_hit01.efkefc"
        output = native_path.with_name("resaved.efkefc")
        compiled = native_path.with_name("exported.efk")
        self.editor("ART_WORKBENCH_EFFEKSEER", "-cui", "-in", native_path, "-o", output, "-e", compiled, "-m", "1.6")
        self.assertTrue(output.read_bytes().startswith(b"EFKE"))
        self.assertTrue(compiled.read_bytes().startswith(b"SKFE"))
        manifest, signed = unpack(self.lifecycle.checkout_package(checkout["checkout_id"]))
        native_key = "files/effekseer/Effects/ef_parts_hit01.efkefc"
        texture_key = "files/effekseer/Effects/Textures/tx_hit01_256.png"
        preserved_key = "files/effekseer/Effects/Textures/tx_smoke01_256.png"
        with Image.open(BytesIO(signed[texture_key])) as tex:
            recolor = ImageOps.colorize(tex.convert("RGB").convert("L"), "#06122b", "#34bfff").convert("RGBA")
            recolor.putalpha(tex.convert("RGBA").getchannel("A"))
        edited = {**signed, native_key: output.read_bytes(), texture_key: png(recolor)}
        payload = pack(manifest["kind"], edited, **{k: v for k, v in manifest.items() if k not in ("kind", "files", "schema_version")})
        result = self.lifecycle.checkin("native-fx-return", checkout["checkout_id"], payload)
        old, new = [self.version(id_) for id_ in (checkout["base_version_id"], result["version_id"])]
        self.assertEqual(new["parent_id"], old["id"])
        self.assertTrue(new["manifest"]["native_roundtrip"]["baked_preview"])
        self.assertTrue(new["manifest"]["native_roundtrip"]["source_overrides"])
        self.assertNotEqual([f["sha256"] for f in old["manifest"]["frames"]], [f["sha256"] for f in new["manifest"]["frames"]])
        self.assertEqual(self.service.version_file(new["id"], preserved_key[6:]), signed[preserved_key])
        self.assertEqual(self.service.version_file(new["id"], native_key[6:]), edited[native_key])
        self.assertEqual(self.service.version_file(new["id"], texture_key[6:]), edited[texture_key])
