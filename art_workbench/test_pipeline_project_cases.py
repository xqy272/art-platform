"""Cook and consume two representative local projects in one scene each."""
from __future__ import annotations

from io import BytesIO
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from zipfile import ZipFile

from .pipeline_media import execute
from .pipeline_project_cases import combined_project, project_cases
from .test_pipeline_media import godot_executable


PROBE='''extends SceneTree
var issues: PackedStringArray = []
var markers: PackedStringArray = []
func _initialize() -> void:
    call_deferred("run_fixture")
func check(value: bool, description: String) -> void:
    if not value:
        issues.append(description)
func run_fixture() -> void:
    var scene: Node = (load("res://acceptance.tscn") as PackedScene).instantiate()
    root.add_child(scene)
    await process_frame
    var actor: AnimatedSprite2D = scene.get_node("actor/AssetScene/Asset")
    check(actor.sprite_frames.get_animation_names().size() >= 5, "role action slots")
    check(not actor.centered and actor.offset.y < 0, "role anchored")
    check(actor.has_signal("art_event"), "role event signal")
    actor.connect("art_event", func(name: String, _payload: Variant) -> void: markers.append(name))
    var action: StringName = &"jump_right" if actor.sprite_frames.has_animation(&"jump_right") else &"interact_north"
    actor.play(action)
    var layer: TileMapLayer = scene.get_node("terrain/AssetScene/Terrain")
    check(layer.get_used_cells().size() > 0, "terrain real cells")
    var td: TileData = layer.get_cell_tile_data(Vector2i(0,0))
    check(td != null and td.get_collision_polygons_count(0) == 1, "terrain collider")
    if action == &"jump_right":
        check(td != null and td.get_collision_polygons_count(0) == 1 and td.get_collision_polygon_points(0,0).size() == 3, "slope collision")
        check(scene.get_node("terrain/AssetScene/grass_detail") is TileMapLayer, "terrain overlay")
        check(scene.get_node("terrain/AssetScene/Marker1").get_meta("map_role") == "spawn", "map spawn marker")
    var backdrop: Node = scene.get_node("backdrop/AssetScene")
    check(backdrop.get_child_count() >= 1 and backdrop.get_child(0) is Parallax2D, "native parallax layer")
    var base: Parallax2D = backdrop.get_child(0)
    var before_scroll := base.scroll_offset
    var effect: Node = scene.get_node("effect/AssetScene")
    if effect.has_node("flash"):
        var flash: Sprite2D = effect.get_node("flash")
        var smoke: Sprite2D = effect.get_node("smoke")
        check(flash.material.blend_mode == CanvasItemMaterial.BLEND_MODE_ADD, "independent additive FX")
        check(smoke.material.blend_mode == CanvasItemMaterial.BLEND_MODE_MIX, "ordinary alpha FX")
    else:
        check(effect.get_node("Asset") is AnimatedSprite2D, "pixel FX playback")
    for index: int in range(3):
        var button: Button = scene.get_node("hud/Example" + str(index))
        var normal: StyleBoxTexture = button.get_theme_stylebox("normal")
        var focus: StyleBoxTexture = button.get_theme_stylebox("focus")
        check(normal.texture != null and focus.texture != null and normal.texture != focus.texture, "UI state resource")
        check(button.size.x >= button.get_minimum_size().x, "UI content size")
    (scene.get_node("hud/Example0") as Button).grab_focus()
    await process_frame
    check((scene.get_node("hud/Example0") as Button).has_focus(), "keyboard focus works")
    for i: int in range(40):
        await process_frame
    check(markers.has("land") or markers.has("interact"), "role timeline hit callback")
    check(base.scroll_offset != before_scroll, "parallax view scrolls")
    if not issues.is_empty():
        printerr("fixture failures: " + ", ".join(issues))
        quit(1)
        return
    print("LOCAL_FIXTURE_PASS: role, events, collisions, effect, parallax, ui, focus")
    quit(0)
'''


def cooked(case):
    result={}
    for step in case["steps"]:
        inputs={role:case["inputs"][key] for role,key in step["inputs"].items()}
        result[step["id"]]=execute(step["method"],inputs,step["params"])
    return result


def verify_combined_project(package,exe):
    with tempfile.TemporaryDirectory(prefix="art-project-fixture-") as tmp:
        root=Path(tmp)
        with ZipFile(BytesIO(package)) as archive:
            for item in archive.infolist():
                target=root/item.filename
                if not target.resolve().is_relative_to(root.resolve()): raise ValueError("unsafe fixture path")
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(archive.read(item))
        (root/"verify_fixture.gd").write_text(PROBE,encoding="utf-8")
        outputs=[]
        for flags in (("--editor","--import","--quit"),("--script","res://verify_fixture.gd","--fixed-fps","60","--quit-after","150")):
            process=subprocess.run([str(exe),"--headless","--path",str(root),"--log-file",str(root/"engine.log"),*flags],capture_output=True,timeout=60,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
            output=(process.stdout+process.stderr).decode("utf-8",errors="replace")
            outputs.append(output)
            if process.returncode or "ERROR:" in output:
                raise AssertionError(output)
        if "LOCAL_FIXTURE_PASS" not in outputs[-1]: raise AssertionError(outputs[-1])
        return outputs[-1]


class ProjectCaseInvariants(unittest.TestCase):
    def test_unrelated_slots_and_source_bytes_survive_revision(self):
        for case in project_cases():
            with self.subTest(case=case["id"]):
                result=cooked(case)
                before,after=result["actor"],result["actor2"]
                clips=[f for f in before.files if f.startswith("clips/") and "/frames/" in f]
                changes=[f for f in clips if before.files[f]!=after.files[f]]
                self.assertEqual(len(changes),1)
                self.assertIn("interact_north" if case["pixel"] else "jump_right",changes[0])
                bg,bg2=result["background"],result["background2"]
                self.assertNotEqual(bg.files["layers/mid.png" if case["pixel"] else "layers/middle.png"],
                                    bg2.files["layers/mid.png" if case["pixel"] else "layers/middle.png"])
                if not case["pixel"]:self.assertEqual(bg.files["layers/far.png"],bg2.files["layers/far.png"])
                for state in ("normal","pressed","disabled"):
                    self.assertEqual(result["hud"].files[f"states/{state}.png"],result["hud2"].files[f"states/{state}.png"])
                self.assertNotEqual(result["hud"].files["states/focus.png"],result["hud2"].files["states/focus.png"])

    @unittest.skipUnless(godot_executable(),"Godot not installed")
    def test_two_projects_consume_five_native_asset_kinds_in_same_scene(self):
        for case in project_cases():
            with self.subTest(case=case["id"]):
                package=combined_project(case,cooked(case))
                result=verify_combined_project(package,godot_executable())
                self.assertIn("LOCAL_FIXTURE_PASS",result)


if __name__=="__main__":unittest.main()
