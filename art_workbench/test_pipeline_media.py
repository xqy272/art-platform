"""Media invariants and actual local decoder/renderer/engine integration."""
from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from zipfile import ZipFile

from PIL import Image, ImageDraw

from .errors import WorkbenchError
from .pipeline_common import fingerprint, json_bytes, png
from .pipeline_media import execute, methods
from .pipeline_video import ffmpeg_executable
from .pipeline_effekseer import available as effekseer_available

ROOT=Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).with_name("data") / "samples" / "lantern.png"


def picture(rgba=(220,30,60,255),size=(16,16)):
    return png(Image.new("RGBA",size,rgba))


def decoded(data):
    im=Image.open(BytesIO(data));im.load();return im.convert("RGBA")


class MediaInvariants(unittest.TestCase):
    def test_public_registry_and_original_input_are_traceable(self):
        catalog=methods()
        self.assertEqual(len({m["id"] for m in catalog}),len(catalog))
        self.assertIn("local.refine@1", {m["id"] for m in catalog})
        for entry in catalog:
            self.assertTrue(set(("id","name","description","input_roles","params_schema","status"))<=set(entry))
            self.assertFalse(entry["generative"])
        source=FIXTURE.read_bytes()
        result=execute("local.resize@1",{"source":source},{"width":128,"height":192,"sampling":"lanczos"})
        self.assertEqual(decoded(result.files["primary.png"]).size,(128,192))
        entry=json.loads(result.files["recipe.json"])["inputs"][0]
        self.assertEqual(entry["key"],"source")
        self.assertEqual(result.files[entry["file"]],source)
        self.assertEqual(entry["sha256"],fingerprint(source))

    def test_source_input_roles_cannot_create_file_directory_conflicts(self):
        result=execute("local.resize@1",{"source":picture(),"source/frame0":picture((10,15,20,255))},
                       {"width":8,"height":8})
        recipe=json.loads(result.files["recipe.json"])
        self.assertEqual({entry["key"] for entry in recipe["inputs"]},{"source","source/frame0"})
        keys=tuple(result.files)
        self.assertFalse(any(b.startswith(a+"/") for a in keys for b in keys))
        exported=execute("export.godot@1",{**result.files,"source":picture()},{"manifest":result.metadata})
        with ZipFile(BytesIO(exported.files["godot-project.zip"])) as archive:
            names=archive.namelist()
            self.assertFalse(any(b.startswith(a+"/") for a in names for b in names))

    def test_hard_preserve_copies_all_rgba_including_hidden_rgb(self):
        base=Image.new("RGBA",(8,5),(18,52,43,0))
        base.putpixel((0,0),(3,79,214,123))
        base.putpixel((4,3),(1,11,99,255))
        mask=Image.new("L",base.size)
        ImageDraw.Draw(mask).rectangle((2,1,5,4),fill=255)
        edited=Image.new("RGBA",base.size,(254,7,60,171))
        result=execute("local.masked_composite@1",{"source":png(base),"edited":png(edited),"mask":png(mask)},{})
        out=decoded(result.files["primary.png"])
        for y in range(base.height):
            for x in range(base.width):
                self.assertEqual(out.getpixel((x,y)),edited.getpixel((x,y)) if mask.getpixel((x,y)) else base.getpixel((x,y)))
        self.assertEqual(result.metadata["hard_preserved_pixels"],24)
        with self.assertRaises(WorkbenchError):
            execute("local.masked_composite@1",{"source":png(base),"edited":png(edited),"mask":picture(size=base.size)},{})

    def test_pixel_palette_is_explicit_and_resize_does_not_blur_alpha(self):
        original=Image.new("RGBA",(8,8),(130,90,80,255));original.putpixel((0,0),(210,20,15,30))
        result=execute("local.pixelize@1",{"source":png(original)},
                       {"width":4,"height":4,"palette":["#AA0000","#003399"],"alpha_threshold":128})
        values=set(decoded(result.files["primary.png"]).get_flattened_data())
        self.assertLessEqual(values,{(170,0,0,255),(0,51,153,255),(0,0,0,0)})
        self.assertIn("不代表原生像素生成",result.metadata["limitations"][0])

    def test_chroma_protects_real_green_and_removes_green_spill(self):
        source=Image.new("RGBA",(3,1));source.putdata([(0,255,0,255),(90,155,80,200),(0,255,0,255)])
        protect=Image.new("L",(3,1));protect.putpixel((2,0),255)
        result=execute("local.chroma@1",{"source":png(source),"protect":png(protect)},
                       {"key":"green","threshold":80,"softness":40,"despill":1})
        pixels=list(decoded(result.files["primary.png"]).get_flattened_data())
        self.assertEqual(pixels[0],(0,0,0,0));self.assertEqual(pixels[2],(0,255,0,255))
        self.assertLessEqual(pixels[1][1],max(pixels[1][0],pixels[1][2]))

    def test_sequence_retime_selection_preserves_frame_bytes_and_maps_events(self):
        inputs={"a":picture(),"b":picture((30,200,60,180)),"c":picture((0,5,220,255))}
        result=execute("sequence.edit@1",inputs,{"frames":["a","b","c"],"durations_ms":[70,130,200],
                       "select":[0,2],"target_duration_ms":540,"events":[{"name":"hit","frame":2},{"name":"removed","frame":1}],"loop":False})
        self.assertEqual(result.files["frames/0000.png"],inputs["a"])
        self.assertEqual(result.files["frames/0001.png"],inputs["c"])
        self.assertEqual(sum(f["duration_ms"] for f in result.metadata["frames"]),540)
        self.assertEqual(result.metadata["events"][0]["frame"],1)
        self.assertEqual(result.metadata["omitted_events"][0]["name"],"removed")
        with Image.open(BytesIO(result.files["preview.png"])) as animation:
            self.assertEqual(animation.n_frames,2)
            animation.seek(1)
            self.assertEqual(round(animation.info["duration"]),400)

    def test_sheet_roundtrip_preserves_frame_pixels(self):
        inputs={"a":picture(),"b":picture((30,200,60,180)),"c":picture((0,5,220,255))}
        result=execute("sequence.sheet@1",inputs,{"frames":["a","b","c"],"columns":2,"durations_ms":[80,90,100]})
        back=execute("sequence.sheet@1",{"source":result.files["sheet.png"]},
                     {"cell_width":16,"cell_height":16,"count":3,"durations_ms":[80,90,100]})
        for index,key in enumerate(inputs):
            self.assertEqual(decoded(back.files[f"frames/{index:04d}.png"]).tobytes(),decoded(inputs[key]).tobytes())

    def test_vfx_stage_change_does_not_change_other_stage(self):
        params={"width":48,"height":48,"fps":20,"duration_ms":600,
                "stages":[{"id":"flight","effect":"dust","duration_ms":300,"seed":7},
                          {"id":"hit","effect":"hit","start_ms":300,"duration_ms":300,"color":"#FFAA22"}]}
        first=execute("vfx.procedural@1",{},params)
        second=execute("vfx.procedural@1",{},{**params,"stages":[params["stages"][0],{**params["stages"][1],"color":"#66CCFF"}]})
        self.assertTrue(any(decoded(first.files[f["file"]]).getbbox() for f in first.metadata["frames"]))
        flight=[name for name in first.files if name.startswith("stages/flight/")]
        self.assertTrue(flight)
        for name in flight: self.assertEqual(first.files[name],second.files[name])
        self.assertNotEqual(first.files["stages/hit/0002.png"],second.files["stages/hit/0002.png"])

    def test_terrain_adjacency_and_source_collision_metadata(self):
        atlas=Image.new("RGBA",(16,8));atlas.paste(Image.new("RGBA",(8,8),(10,80,20,255)),(0,0));atlas.paste(Image.new("RGBA",(8,8),(90,70,20,255)),(8,0))
        result=execute("terrain.map@1",{"source":png(atlas)}, {"tile_width":8,"tile_height":8,"grid":[[0,1],[1,-1]],"collision_ids":[0]})
        tiled=json.loads(result.files["tiled/map.tmj"])
        self.assertEqual(tiled["layers"][0]["data"],[1,2,2,0])
        tileset=json.loads(result.files["tiled/terrain.tsj"])
        self.assertEqual(tileset["tiles"][0]["objectgroup"]["objects"][0]["width"],8)
        with self.assertRaises(WorkbenchError) as raised:
            execute("terrain.map@1",{"source":png(atlas)},{"tile_width":8,"tile_height":8,"grid":[[0,1]],"edges":{"0":[0,1,0,0],"1":[0,0,0,2]}})
        self.assertEqual(raised.exception.code,"terrain_adjacency_conflict")

    def test_parallax_endpoint_missing_coverage_is_actionable(self):
        result=execute("background.parallax@1",{"sky":picture(size=(40,24))},
                       {"width":40,"height":24,"camera_end":[20,0],"layers":[{"id":"sky","input":"sky","factor_x":.5}]})
        self.assertFalse(result.metadata["endpoint_coverage_ok"])
        self.assertEqual(result.metadata["layers"][0]["uncovered_camera_endpoints"],[[20,0]])
        repeated=execute("background.parallax@1",{"sky":picture(size=(40,24))},
                         {"width":40,"height":24,"camera_end":[20,0],"layers":[{"id":"sky","input":"sky","factor_x":.5,"repeat_x":True}]})
        self.assertTrue(repeated.metadata["endpoint_coverage_ok"])

    def test_four_edge_autotile_uses_actual_neighbor_mask(self):
        atlas=Image.new("RGBA",(16*4,4))
        for i in range(16): atlas.paste(Image.new("RGBA",(4,4),(i*15,30,150,255)),(i*4,0))
        params={"tile_width":4,"tile_height":4,"terrain_grid":[[1,1],[1,1]],"rule_tiles":{"1":{str(i):i for i in range(16)}}}
        result=execute("terrain.autotile@1",{"source":png(atlas)},params)
        self.assertEqual(result.metadata["grid"],[[6,12],[3,9]])
        with self.assertRaises(WorkbenchError) as raised:
            execute("terrain.autotile@1",{"source":png(atlas)},{**params,"rule_tiles":{"1":{"0":0}}})
        self.assertEqual(raised.exception.code,"terrain_rule_missing")

    def test_tiled_roundtrip_preserves_native_layers_polygon_and_edit(self):
        source=picture(size=(16,8))
        base=execute("terrain.map@1",{"source":source},{"tile_width":8,"tile_height":8,"grid":[[0,1]],
                     "overlays":[{"id":"foreground","grid":[[-1,1]],"opacity":.5}],
                     "collision_polygons":{"0":[[0,8],[8,0],[8,8]]},"objects":[{"name":"入口","role":"spawn","x":5,"y":6}]})
        changed=json.loads(base.files["tiled/map.tmj"])
        changed["layers"][0]["data"][1]=1
        inputs={key:value for key,value in base.files.items() if key.startswith("tiled/")}
        inputs["tiled/map.tmj"]=json_bytes(changed)
        back=execute("source.tiled_import@1",inputs,{"expected_unchanged":{"tiled/tiles.png":fingerprint(source)}})
        self.assertEqual(back.metadata["grid"],[[0,0]])
        self.assertEqual(back.metadata["tiled_source_layers"],["terrain","foreground"])
        self.assertEqual(back.metadata["collision_polygons"]["0"],[[0,8],[8,0],[8,8]])
        self.assertEqual(back.metadata["map_objects"][0]["type"],"spawn")
        self.assertEqual(back.files["editable-tiled/map.tmj"],inputs["tiled/map.tmj"])

    def test_nine_slice_preserves_corners_and_reports_text_area(self):
        im=Image.new("RGBA",(12,12),(30,60,90,255));im.putpixel((0,0),(255,0,0,255));im.putpixel((11,11),(0,255,0,255))
        result=execute("ui.nine_slice@1",{"normal":png(im),"focus":png(im)},
                       {"states":{"normal":"normal","focus":"focus"},"margins":[3,3,3,3],"sizes":[[30,20],[64,24],[90,32]],"content_margins":[5,4,5,4]})
        out=decoded(result.files["previews/normal-90x32.png"])
        self.assertEqual(out.getpixel((0,0)),(255,0,0,255));self.assertEqual(out.getpixel((89,31)),(0,255,0,255))
        self.assertEqual(result.metadata["content_margins"],[5,4,5,4])

    def test_rigid_parts_change_pose_with_same_editable_rig(self):
        part=Image.new("RGBA",(4,12),(200,30,60,255));part.putpixel((0,0),(10,200,30,255))
        params={"width":32,"height":32,"frame_count":3,"durations_ms":[100]*3,"sampling":"nearest",
                "bones":[{"id":"root","x":16,"y":16},{"id":"arm","parent":"root","input":"arm","pivot":[2,1]}],
                "tracks":{"arm":[{"frame":0,"angle_deg":0},{"frame":2,"angle_deg":90}]},"events":[{"name":"hit","frame":1}]}
        result=execute("rig.cutout_bake@1",{"arm":png(part)},params)
        self.assertNotEqual(result.files["frames/0000.png"],result.files["frames/0002.png"])
        self.assertEqual(json.loads(result.files["rig.json"]),params)
        self.assertEqual(result.metadata["events"][0]["time_ms"],100)
        with self.assertRaises(WorkbenchError):
            execute("rig.cutout_bake@1",{"arm":png(part)},{**params,"bones":[{"id":"root","parent":"arm"},{"id":"arm","parent":"root","input":"arm"}]})

    def test_character_independent_slots_and_missing_required_directions(self):
        inputs={"a":picture(),"b":picture((30,200,60,180))}
        clips=[{"id":"walk_right","action":"walk","direction":"right","frames":["a","b"],"durations_ms":[100,100]},
               {"id":"idle_right","action":"idle","direction":"right","frames":["a"],"durations_ms":[200]}]
        result=execute("character.clips@1",inputs,{"identity":"left-hand-lantern","clips":clips,"required_actions":["walk","idle"],"required_directions":["right"]})
        self.assertEqual(result.files["clips/walk_right/frames/0001.png"],inputs["b"])
        self.assertEqual(len(result.metadata["clips"]),2)
        with self.assertRaises(WorkbenchError) as raised:
            execute("character.clips@1",inputs,{"identity":"traveller","clips":clips,"required_actions":["walk"],"required_directions":["right","left"]})
        self.assertEqual(raised.exception.code,"character_slots_missing")

    def test_source_roundtrip_preserves_unmodified_dependencies_and_rejects_missing(self):
        original={"drawing.project":b"opaque source fixture", "palette.json":json_bytes(["#333333"]),"preview.png":picture()}
        checkout=execute("source.checkout@1",original,{"tool":"binary-preservation fixture"})
        edited={**original,"drawing.project":b"new edited source bytes"}
        imported=execute("source.verify_return@1",edited,{"checkout":checkout.metadata["checkout"],"preserve":["palette.json"]})
        self.assertEqual(imported.metadata["changed_files"],["drawing.project"])
        with self.assertRaises(WorkbenchError) as raised:
            execute("source.verify_return@1",{"drawing.project":b"changed"},{"checkout":checkout.metadata["checkout"]})
        self.assertEqual(raised.exception.code,"source_dependency_missing")

    def test_native_ase_source_roundtrip_keeps_real_layer_tag_palette_and_slice(self):
        source={"body":picture(size=(8,8)),"lamp":picture((255,215,35,255),(4,4))}
        params={"width":12,"height":12,"layers":[{"name":"身体"},{"name":"提灯"}],
                "frames":[{"duration_ms":80,"cels":[{"layer":0,"input":"body","x":2,"y":2},{"layer":1,"input":"lamp","x":6,"y":4}]},
                          {"duration_ms":140,"cels":[{"layer":0,"input":"body","x":2,"y":2},{"layer":1,"input":"lamp","x":7,"y":5}]}],
                "tags":[{"name":"idle","from":0,"to":1}],"palette":["#FFDD33","#DD1133"],
                "slices":[{"name":"foot","keys":[{"frame":0,"bounds":[2,2,8,8],"pivot":[4,8]}]}]}
        first=execute("source.aseprite_export@1",source,params)
        submitted=first.files["editable.aseprite"]
        self.assertEqual(submitted[4:6],b"\xe0\xa5")
        returned=execute("source.aseprite_import@1",{"source":submitted},
                         {"required_tags":["idle"],"required_slices":["foot"],"required_palette":params["palette"]})
        self.assertEqual(returned.files["editable.aseprite"],submitted)
        self.assertEqual([l["name"] for l in returned.metadata["aseprite"]["layers"]],["身体","提灯"])
        self.assertEqual(returned.metadata["aseprite"]["slices"][0]["keys"][0]["pivot"],[4,8])
        self.assertEqual([v["duration_ms"] for v in returned.metadata["frames"]],[80,140])
        self.assertEqual(decoded(returned.files["frames/0000.png"]).getpixel((6,4)),(255,215,35,255))
        with self.assertRaises(WorkbenchError):
            execute("source.aseprite_import@1",{"source":submitted},{"required_tags":["walk"]})

    def test_safe_file_names_unknown_arguments_and_invalid_sequence_are_rejected(self):
        for inputs,params in (({"../private":picture()},{"width":2,"height":2}),
                              ({"source":picture()},{"width":2,"height":2,"invented":True})):
            with self.assertRaises(WorkbenchError): execute("local.resize@1",inputs,params)
        with self.assertRaises(WorkbenchError):
            execute("sequence.edit@1",{"source":picture()},{"frames":["source"],"durations_ms":[0]})


class InstalledMediaIntegration(unittest.TestCase):
    @unittest.skipUnless(ffmpeg_executable(),"FFmpeg not installed")
    def test_mp4_extraction_has_real_pts_and_exact_frame_count(self):
        exe=ffmpeg_executable()
        with tempfile.TemporaryDirectory(prefix="art-video-test-") as tmp:
            root=Path(tmp)
            for i in range(5): (root/f"frame_{i:04d}.png").write_bytes(picture((i*40,70,200-i*30,255),(32,32)))
            process=subprocess.run([str(exe),"-nostdin","-hide_banner","-loglevel","error","-framerate","5","-i",str(root/"frame_%04d.png"),"-c:v","libx264","-pix_fmt","yuv420p",str(root/"source.mp4")],capture_output=True,timeout=25,creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
            self.assertEqual(process.returncode,0,process.stderr.decode(errors="replace"))
            result=execute("video.extract@1",{"source":(root/"source.mp4").read_bytes()},{"duration_ms":1000,"fps":5,"max_width":32,"max_height":32})
        self.assertEqual(len(result.metadata["frames"]),5)
        self.assertEqual([round(v["source_time_seconds"],3) for v in result.metadata["source_video_frames"]],[0,.2,.4,.6,.8])
        self.assertTrue(result.metadata["extraction"]["actual_pts"])

    @unittest.skipUnless(effekseer_available(),"Pinned Effekseer not installed")
    def test_existing_pinned_renderer_produces_visible_frames_and_editable_recipe(self):
        result=execute("vfx.effekseer@1",{}, {"width":64,"height":64,"fps":20,"stages":[{"id":"hit","preset":"hit.spark","duration_ms":300}]})
        self.assertEqual(len(result.metadata["frames"]),6)
        self.assertTrue(any(decoded(result.files[f["file"]]).getbbox() for f in result.metadata["frames"]))
        self.assertIn("effekseer/Effects/ef_parts_hit01.efkefc",result.files)
        self.assertIn("effect-recipe.json",result.files)

    @unittest.skipUnless(effekseer_available(),"Pinned Effekseer not installed")
    def test_effekseer_revision_reuses_unchanged_stage_bytes(self):
        original=execute("vfx.effekseer@1",{}, {"width":48,"height":48,"fps":20,"stages":[
            {"id":"flight","preset":"fire.projectile","duration_ms":300},
            {"id":"hit","preset":"hit.spark","duration_ms":200}]})
        changed=execute("vfx.effekseer_revise@1",original.files,{"changes":[{"id":"hit","tint":"#66CCFF"}]})
        self.assertEqual(changed.metadata["preserved_stage_ids"],["flight"])
        frames=[f for f in original.metadata["frames"] if f["stage_id"]=="flight"]
        self.assertTrue(frames)
        for frame in frames: self.assertEqual(original.files[frame["file"]],changed.files[frame["file"]])


def godot_executable():
    configured = os.getenv("ART_WORKBENCH_GODOT")
    executable = configured or shutil.which("godot4") or shutil.which("godot")
    if executable and (path := Path(executable)).is_file():
        return path.resolve()
    return None


@unittest.skipUnless(godot_executable(),"Godot not installed")
class GodotResourceIntegration(unittest.TestCase):
    def _load(self,result):
        exported=execute("export.godot@1",result.files,{"manifest":result.metadata,"pixel":True})
        with tempfile.TemporaryDirectory(prefix="art-godot-test-") as tmp:
            root=Path(tmp)
            with ZipFile(BytesIO(exported.files["godot-project.zip"])) as archive:
                for item in archive.infolist():
                    target=root/item.filename
                    self.assertTrue(target.resolve().is_relative_to(root.resolve()))
                    target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(archive.read(item))
            for options in (("--editor","--import","--quit"),("--quit-after","8")):
                process=subprocess.run([str(godot_executable()),"--headless","--path",str(root),"--log-file",str(root/"engine.log"),*options],capture_output=True,timeout=45,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
                output=(process.stdout+process.stderr).decode("utf-8",errors="replace")
                self.assertEqual(process.returncode,0,output)
                self.assertNotIn("SCRIPT ERROR",output)
                self.assertNotIn("ERROR:",output)
        return exported

    def test_animation_event_rig_resource_and_frozen_export_zip(self):
        result=execute("sequence.edit@1",{"a":picture(),"b":picture((30,200,60,180))},
                       {"frames":["a","b"],"durations_ms":[80,170],"events":[{"name":"impact","frame":1}]})
        exported=self._load(result)
        self.assertIn(b'"duration": 170.0',exported.files["animation.tres"])
        self.assertIn(b'signal art_event',exported.files["event_player.gd"])

    def test_native_tileset_collision_and_parallax_resources_load(self):
        tile=execute("terrain.map@1",{"source":picture(size=(16,16))},{"tile_width":16,"tile_height":16,"grid":[[0,0],[0,-1]],"collision_ids":[0]})
        self._load(tile)
        bg=execute("background.parallax@1",{"far":picture(size=(64,64))},{"width":64,"height":64,"camera_end":[20,0],"layers":[{"id":"far","input":"far","repeat_x":True,"factor_x":.3}]})
        self._load(bg)

    def test_tiled_mixed_wang_projection_configures_real_godot_tiles(self):
        tile = execute("terrain.map@1", {"source": picture(size=(32, 16))},
                       {"tile_width": 16, "tile_height": 16, "grid": [[0, 0], [0, 0]], "collision_ids": [0]})
        source = dict(tile.files)
        ts = json.loads(source["tiled/terrain.tsj"])
        ts["wangsets"] = [{"name": "Moss", "type": "mixed", "tile": -1,
                           "colors": [{"name": "Moss", "color": "#37885d", "tile": 0, "probability": 1}],
                           "wangtiles": [{"tileid": 0, "wangid": [1] * 8},
                                         {"tileid": 1, "wangid": [0, 1, 0, 1, 0, 1, 0, 1]}]}]
        source["tiled/terrain.tsj"] = json.dumps(ts).encode()
        result = execute("source.tiled_import@1", source, {})
        self.assertTrue(result.metadata["wang_projection"]["sets"][0]["runtime_supported"])
        self.assertFalse(result.metadata["wang_projection"]["overlap_conflicts"])
        self.assertEqual(result.files["editable-tiled/terrain.tsj"], source["tiled/terrain.tsj"])
        self.assertEqual(json.loads(result.files["tiled/terrain.tsj"])["wangsets"], ts["wangsets"])
        self._load(result)

    def test_aseprite_native_tags_export_separate_animations(self):
        result = execute("source.aseprite_export@1", {"x": picture(size=(16, 16))}, {
            "width": 16, "height": 16, "layers": [{"name": "body"}],
            "frames": [{"duration_ms": d, "cels": [{"layer": 0, "input": "x"}]} for d in (60, 90, 160)],
            "tags": [{"name": "attack", "from": 0, "to": 2, "direction": 2, "repeat": 2}],
        })
        attack = result.metadata["native_clips"][0]
        self.assertEqual(attack["source_indices"], [0, 1, 2, 1])
        exported = self._load(result)
        self.assertIn(b'ase_tag_1', exported.files["animation.tres"])

    def test_ui_states_and_nine_slice_resources_load(self):
        ui=execute("ui.nine_slice@1",{"normal":picture(size=(16,16)),"focus":picture((200,150,50,255))},
                   {"states":{"normal":"normal","focus":"focus"},"margins":[3,3,3,3],"sizes":[[80,32],[160,48],[240,64]]})
        self._load(ui)

    def test_native_additive_and_normal_effect_layers_load(self):
        result=execute("vfx.procedural@1",{}, {"width":32,"height":32,"fps":20,"duration_ms":500,"stages":[
            {"id":"smoke","effect":"smoke","color":"#888899"},
            {"id":"flash","effect":"glow","blend":"add","start_ms":100,"duration_ms":300}]})
        exported=self._load(result)
        self.assertIn(b'BLEND_MODE_ADD',exported.files["effect_player.gd"])
        self.assertIn(b'BLEND_MODE_MIX',exported.files["effect_player.gd"])


if __name__=="__main__": unittest.main()
