"""Portable source bundles and fixed Godot resources, never user code."""
from __future__ import annotations

from io import BytesIO
import json
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .pipeline_common import (
    bad, fields, fingerprint, image, integer, json_bytes, number, png, portable,
    text,
)
from .errors import WorkbenchError


def _zip(files):
    buffer=BytesIO()
    with ZipFile(buffer,"w",compression=ZIP_DEFLATED) as archive:
        for name,data in sorted(files.items()):
            portable(name)
            info=ZipInfo(name,(1980,1,1,0,0,0))
            info.compress_type=ZIP_DEFLATED
            archive.writestr(info,data)
    return buffer.getvalue()


def _manifest(inputs,params):
    if "manifest" in params:
        value=params["manifest"]
    else:
        try: value=json.loads(inputs.get("manifest.json",b"{}"))
        except (ValueError,UnicodeError): bad("源制作清单不能解码。")
    if not isinstance(value,dict): bad("需要源制作清单对象。")
    return value


def source_bundle(inputs,params):
    fields(params,("manifest","tool","expected_hashes"))
    if not inputs: bad("签出需要明确的可编辑源和依赖。")
    tool=params.get("tool","portable-source")
    text(tool,"工具说明",80)
    expected=params.get("expected_hashes",{})
    if not isinstance(expected,dict): bad("预期源指纹应为文件名到哈希的对象。")
    for name,digest in expected.items():
        if name not in inputs or fingerprint(inputs[name])!=digest:
            bad("签出的基底源已变更，请重新读取版本。", "source_version_changed")
    files={"editable/"+portable(name):data for name,data in inputs.items()}
    checkout={"schema_version":1,"tool":tool,"files":[{"path":name,"sha256":fingerprint(data),"bytes":len(data)}
               for name,data in sorted(inputs.items())],"manifest":_manifest(inputs,params)}
    files["checkout.json"]=json_bytes(checkout)
    for name,data in inputs.items():
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):continue
        try:
            with image(inputs,name) as im:preview=png(im);w,h=im.size
            break
        except WorkbenchError:continue
    else:bad("签出包缺少可核对的静态PNG预览。请提供源项目的真实预览。", "preview_missing")
    files["result.png"]=preview
    files["source-package.zip"]=_zip({k:v for k,v in files.items() if k!="result.png"})
    return files,{"kind":"source-package","width":w,"height":h,"primary_file":"result.png",
                  "package_file":"source-package.zip","checkout":checkout,
                  "limitations":["通用源包逐字节保留格式与依赖，不声称已运行本机未安装的专业编辑器。"]}


def verify_roundtrip(inputs,params):
    fields(params,("checkout","preserve"),("checkout",))
    checkout=params["checkout"]
    if not isinstance(checkout,dict) or not isinstance(checkout.get("files"),list): bad("导回需要签出时的清单。")
    preserve=params.get("preserve",[])
    if not isinstance(preserve,list): bad("保持文件范围需要列表。")
    originals={item["path"]:item["sha256"] for item in checkout["files"] if isinstance(item,dict) and "path" in item and "sha256" in item}
    if len(originals)!=len(checkout["files"]): bad("签出清单重复或字段不完整。")
    missing=set(originals)-set(inputs)
    if missing: bad("导回缺少签出依赖，原版本未修改。", "source_dependency_missing")
    if set(preserve)-set(originals): bad("保持范围包含未签出的文件。")
    changed=[]
    for name,digest in originals.items():
        if fingerprint(inputs[name])!=digest:
            if name in preserve: bad("声明保持的外部源发生变化，拒绝覆盖。", "source_preserve_changed")
            changed.append(name)
    files,metadata=source_bundle(inputs,{"tool":checkout.get("tool","portable-source"),"manifest":checkout.get("manifest",{})})
    metadata.update(kind="source-return",changed_files=changed,added_files=sorted(set(inputs)-set(originals)),
                    preserved_files=preserve)
    return files,metadata


def _godot_string(value):
    # Godot quoted String syntax accepts the JSON subset used by these bounded
    # names and relative resource paths; control characters aren't accepted.
    return json.dumps(value,ensure_ascii=False)


_EVENT_PLAYER='''extends AnimatedSprite2D
signal art_event(event_name: String, payload: Variant)
var _manifest: Dictionary = {}
var _cycles: int = 0

func _ready() -> void:
    var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string("res://asset/manifest.json"))
    if parsed is Dictionary:
        _manifest = parsed
    frame_changed.connect(_on_art_frame)
    animation_changed.connect(_on_art_animation)
    animation_looped.connect(_on_art_looped)
    _on_art_frame()

func _active_clip() -> Dictionary:
    for field: String in ["clips", "native_clips"]:
        for clip: Dictionary in _manifest.get(field, []):
            if String(clip.get("id", "")) == String(animation):
                return clip
    return _manifest

func _on_art_animation() -> void:
    _cycles = 0
    _on_art_frame()

func _on_art_looped() -> void:
    _cycles += 1
    var repeat_count: int = int(_active_clip().get("repeat", 0))
    if repeat_count > 1 and _cycles >= repeat_count:
        pause()
        frame = maxi(0, sprite_frames.get_frame_count(animation) - 1)

func _on_art_frame() -> void:
    var active: Dictionary = _active_clip()
    var frames: Array = active.get("frames", [])
    var anchor: Array = active.get("anchor", [])
    if frame >= 0 and frame < frames.size():
        anchor = frames[frame].get("anchor", anchor)
    if anchor.size() == 2:
        offset = Vector2(-float(anchor[0]), -float(anchor[1]))
    var timeline: Array = active.get("events", [])
    for marker: Dictionary in timeline:
        if int(marker.get("frame", -1)) == frame:
            art_event.emit(String(marker.get("name", "")), marker.get("payload"))
'''

_TERRAIN_PLAYER='''extends Node2D
func _ready() -> void:
    var spec: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://asset/manifest.json"))
    var dimensions: Array = spec["tile_size"]
    var cell := Vector2i(int(dimensions[0]), int(dimensions[1]))
    var texture: Texture2D = load("res://asset/tiled/tiles.png")
    var tiles := TileSet.new()
    tiles.tile_size = cell
    tiles.add_physics_layer()
    tiles.set_physics_layer_collision_layer(0, 1)
    var atlas := TileSetAtlasSource.new()
    atlas.texture = texture
    atlas.texture_region_size = cell
    var atlas_id: int = tiles.add_source(atlas)
    var columns: int = int(spec["tile_columns"])
    var rows: int = int(texture.get_height()) / cell.y
    var collision: Array[int] = []
    for requested: Variant in spec.get("collision_ids", []):
        collision.append(int(requested))
    var polygons: Dictionary = spec.get("collision_polygons", {})
    var native_wang: Array = spec.get("wang_projection", {}).get("sets", [])
    var chosen_wang: Dictionary = {}
    if native_wang.size() == 1 and bool(native_wang[0].get("runtime_supported", false)):
        chosen_wang = native_wang[0]
        tiles.add_terrain_set()
        var mode: String = chosen_wang.get("mode", "mixed")
        if mode == "edge":
            tiles.set_terrain_set_mode(0, TileSet.TERRAIN_MODE_MATCH_SIDES)
        elif mode == "corner":
            tiles.set_terrain_set_mode(0, TileSet.TERRAIN_MODE_MATCH_CORNERS)
        else:
            tiles.set_terrain_set_mode(0, TileSet.TERRAIN_MODE_MATCH_CORNERS_AND_SIDES)
        for color_entry: Dictionary in chosen_wang.get("colors", []):
            tiles.add_terrain(0)
            var color_id := tiles.get_terrains_count(0) - 1
            tiles.set_terrain_name(0, color_id, String(color_entry.get("name", "")))
            tiles.set_terrain_color(0, color_id, Color(String(color_entry.get("color", "#808080"))))
    var bits: Array[int] = [TileSet.CELL_NEIGHBOR_TOP_SIDE, TileSet.CELL_NEIGHBOR_TOP_RIGHT_CORNER,
        TileSet.CELL_NEIGHBOR_RIGHT_SIDE, TileSet.CELL_NEIGHBOR_BOTTOM_RIGHT_CORNER, TileSet.CELL_NEIGHBOR_BOTTOM_SIDE,
        TileSet.CELL_NEIGHBOR_BOTTOM_LEFT_CORNER, TileSet.CELL_NEIGHBOR_LEFT_SIDE, TileSet.CELL_NEIGHBOR_TOP_LEFT_CORNER]
    for y: int in range(rows):
        for x: int in range(columns):
            var coords := Vector2i(x, y)
            atlas.create_tile(coords)
            var index: int = y * columns + x
            var rule: Dictionary = chosen_wang.get("patterns", {}).get(str(index), {})
            if not rule.is_empty():
                var terrain_data: TileData = atlas.get_tile_data(coords, 0)
                terrain_data.terrain_set = 0
                terrain_data.terrain = int(rule["center"]) - 1
                var peer_colors: Array = rule["peers"]
                for bit_index: int in range(bits.size()):
                    if terrain_data.is_valid_terrain_peering_bit(bits[bit_index]):
                        terrain_data.set_terrain_peering_bit(bits[bit_index], int(peer_colors[bit_index]) - 1)
            if collision.has(index) or polygons.has(str(index)):
                var data: TileData = atlas.get_tile_data(coords, 0)
                data.set_collision_polygons_count(0, 1)
                var half := Vector2(cell) / 2.0
                var points := PackedVector2Array([Vector2(-half.x,-half.y), Vector2(half.x,-half.y), Vector2(half.x,half.y), Vector2(-half.x,half.y)])
                if polygons.has(str(index)):
                    points.clear()
                    for point: Array in polygons[str(index)]:
                        points.append(Vector2(float(point[0]),float(point[1])) - half)
                data.set_collision_polygon_points(0, 0, points)
    var layers: Array = spec.get("map_layers", [{"id":"terrain", "grid":spec["grid"]}])
    for layer_spec: Dictionary in layers:
        var layer := TileMapLayer.new()
        layer.tile_set = tiles
        add_child(layer)
        var is_terrain: bool = String(layer_spec["id"]) == "terrain"
        layer.name = "Terrain" if is_terrain else String(layer_spec["id"])
        layer.collision_enabled = is_terrain
        layer.visible = bool(layer_spec.get("visible", true))
        layer.modulate.a = float(layer_spec.get("opacity",1))
        var grid: Array = layer_spec["grid"]
        for y: int in range(grid.size()):
            for x: int in range(grid[y].size()):
                var tile: int = int(grid[y][x])
                if tile >= 0:
                    layer.set_cell(Vector2i(x,y), atlas_id, Vector2i(tile % columns, tile / columns))
        layer.update_internals()
        if is_terrain:
            set_meta("art_cell_count", layer.get_used_cells().size())
    for data: Dictionary in spec.get("map_objects", []):
        var marker := Marker2D.new()
        marker.name = "Marker" + str(int(data["id"]))
        marker.position = Vector2(float(data["x"]),float(data["y"]))
        marker.set_meta("map_name", data["name"])
        marker.set_meta("map_role", data["type"])
        marker.set_meta("map_size", Vector2(float(data["width"]),float(data["height"])))
        add_child(marker)
'''

_PARALLAX_PLAYER='''extends Node2D
var _layers: Array = []
var _spec: Dictionary = {}
var _time := 0.0
func _ready() -> void:
    _spec = JSON.parse_string(FileAccess.get_file_as_string("res://asset/manifest.json"))
    for source: Dictionary in _spec["layers"]:
        var layer := Parallax2D.new()
        layer.ignore_camera_scroll = true
        layer.name = String(source["id"])
        var sprite := Sprite2D.new()
        sprite.centered = false
        sprite.texture = load("res://asset/" + String(source["file"]))
        layer.repeat_size = Vector2(sprite.texture.get_width() if source.get("repeat_x",false) else 0,
                                    sprite.texture.get_height() if source.get("repeat_y",false) else 0)
        layer.repeat_times = 32
        layer.add_child(sprite)
        add_child(layer)
        _layers.append({"node":layer,"source":source})
    _update_camera(0.0)
func _process(delta: float) -> void:
    _time += delta
    _update_camera((sin(_time) + 1.0) / 2.0)
func _update_camera(t: float) -> void:
    var begin: Array = _spec.get("camera",[0,0])
    var ending: Array = _spec.get("camera_end",begin)
    var camera := Vector2(float(begin[0]),float(begin[1])).lerp(Vector2(float(ending[0]),float(ending[1])),t)
    for item: Dictionary in _layers:
        var source: Dictionary = item["source"]
        var layer: Parallax2D = item["node"]
        layer.scroll_offset = Vector2(float(source.get("x",0)),float(source.get("y",0))) - camera * Vector2(float(source["factor_x"]),float(source["factor_y"]))
'''

_EFFECT_PLAYER='''extends Node2D
signal art_event(event_name: String, payload: Variant)
var _layers: Array = []
var _manifest: Dictionary = {}
var _time_ms := 0.0
var _current_frame := -1
func _ready() -> void:
    _manifest = JSON.parse_string(FileAccess.get_file_as_string("res://asset/manifest.json"))
    for stage: Dictionary in _manifest["stages"]:
        var sprite := Sprite2D.new()
        sprite.name = String(stage["id"])
        sprite.centered = false
        var material := CanvasItemMaterial.new()
        material.blend_mode = CanvasItemMaterial.BLEND_MODE_ADD if stage.get("blend", "normal") == "add" else CanvasItemMaterial.BLEND_MODE_MIX
        sprite.material = material
        add_child(sprite)
        var textures: Array[Texture2D] = []
        for file: String in stage["frames"]:
            textures.append(load("res://asset/" + file) as Texture2D)
        _layers.append({"sprite":sprite,"textures":textures,"start":int(stage["start_frame"])})
    _present(0)
func restart_effect() -> void:
    _time_ms = 0.0
    _current_frame = -1
    _present(0)
func _process(delta: float) -> void:
    var duration: float = float(_manifest["duration_ms"])
    var next_time := _time_ms + delta * 1000.0
    if next_time >= duration and _manifest.get("playback", "single") == "loop":
        _current_frame = -1
        next_time = fmod(next_time, duration)
    _time_ms = minf(next_time, duration)
    var elapsed := 0.0
    var frame_index := 0
    var frames: Array = _manifest["frames"]
    for entry: Dictionary in frames:
        elapsed += float(entry["duration_ms"])
        if elapsed > _time_ms or frame_index == frames.size() - 1:
            break
        frame_index += 1
    for marker_index: int in range(_current_frame + 1, frame_index + 1):
        for marker: Dictionary in _manifest.get("events", []):
            if int(marker.get("frame", -1)) == marker_index:
                art_event.emit(String(marker.get("name", "")), marker.get("payload"))
    _present(frame_index)
func _present(frame_index: int) -> void:
    _current_frame = frame_index
    for layer: Dictionary in _layers:
        var sprite: Sprite2D = layer["sprite"]
        var textures: Array = layer["textures"]
        var index: int = frame_index - int(layer["start"])
        sprite.visible = index >= 0 and index < textures.size()
        if sprite.visible:
            sprite.texture = textures[index]
'''


def _animated_resource(clips,inputs):
    external=[];animations=[];textures={}
    for clip in clips:
        durations=clip.get("frames",[])
        if not durations: bad("动画导出缺少帧清单。")
        frames=[]
        for frame in durations:
            file=portable(frame.get("file",""))
            if file not in inputs: bad("动画依赖帧缺失。", "source_dependency_missing")
            with image(inputs,file) as im: pass
            if frame.get("sha256") and fingerprint(inputs[file])!=frame["sha256"]:
                bad("动画帧与源清单指纹不一致。", "source_version_changed")
            duration=integer(frame.get("duration_ms"),"帧时长",11,30000)
            if file not in textures:
                idx=str(len(textures)+1);textures[file]=idx
                external.append(f'[ext_resource type="Texture2D" path={_godot_string("res://asset/"+file)} id="{idx}"]')
            frames.append('{"duration": '+str(float(duration))+', "texture": ExtResource("'+textures[file]+'")}')
        cid=clip.get("id","default")
        text(cid,"动作名",80)
        animations.append('{"frames": ['+','.join(frames)+'], "loop": '+("true" if clip.get("playback")=="loop" else "false")
                          +', "name": &'+_godot_string(cid)+', "speed": 1000.0}')
    return '[gd_resource type="SpriteFrames" load_steps='+str(len(external)+1)+' format=3]\n\n'+'\n'.join(external)+\
           '\n\n[resource]\nanimations = ['+','.join(animations)+']\n'


def godot_export(inputs,params):
    fields(params,("manifest","name","pixel"))
    manifest=_manifest(inputs,params)
    kind=manifest.get("kind",manifest.get("media_kind","image"))
    title=text(params.get("name","Art Asset Preview"),"工程名",80)
    # Only generated fixture scripts are imported/executed in the Godot
    # project. User-supplied project formats go under an ignored source tree.
    files={"source/.gdignore":b""}
    for name,data in inputs.items():
        portable(name)
        runtime=name.endswith(".png") and not name.startswith("source/")
        if name != "source":
            files[("asset/" if runtime else "source/")+name]=data
    if "source" in inputs:
        location = "source/workbench-base.png"
        while any(name == location or name.startswith(location + "/") for name in files):
            location = location.removesuffix(".png") + "-copy.png"
        files[location] = inputs["source"]
    engine_manifest = manifest
    if manifest.get("primary_file") == "source":
        if "source" not in inputs:
            bad("导出缺少主预览或静态图。")
        primary_path = "workbench-base.png"
        while "asset/" + primary_path in files:
            primary_path = primary_path.removesuffix(".png") + "-copy.png"
        files["asset/" + primary_path] = inputs["source"]
        engine_manifest = {**manifest, "primary_file": primary_path}
    files["asset/manifest.json"]=json_bytes(engine_manifest)
    w=integer(manifest.get("width",256),"资源宽",1,8192);h=integer(manifest.get("height",256),"资源高",1,8192)
    vw,vh=max(320,min(1280,w+64)),max(240,min(900,h+64))
    scene='[gd_scene load_steps=2 format=3]\n\n[node name="ArtPreview" type="Node2D"]\n'
    notes=[]
    layered_effect=kind=="effect" and any(s.get("blend")=="add" for s in manifest.get("stages",[]))
    if layered_effect:
        for stage in manifest["stages"]:
            for name in stage.get("frames",[]):
                if name not in inputs: bad("加色效果源层缺失。", "source_dependency_missing")
                with image(inputs,name) as im: pass
        files["effect_player.gd"]=_EFFECT_PLAYER.encode("utf-8")
        scene='[gd_scene load_steps=2 format=3]\n\n[ext_resource type="Script" path="res://effect_player.gd" id="1"]\n'+\
              '\n[node name="ArtPreview" type="Node2D"]\nscript = ExtResource("1")\n'+\
              f'position = Vector2({(vw-w)/2.0}, {(vh-h)/2.0})\n'
    elif kind in ("sequence","rig","effect","character"):
        clips=manifest["clips"] if kind=="character" else [manifest, *manifest.get("native_clips", [])]
        if len(clips)>64: bad("最多导出64个动作。")
        resource=_animated_resource(clips,inputs)
        files["animation.tres"]=resource.encode("utf-8")
        files["event_player.gd"]=_EVENT_PLAYER.encode("utf-8")
        anchor=manifest.get("anchor",[w/2,h])
        if kind=="character": anchor=clips[0].get("anchor",[w/2,h])
        if not isinstance(anchor,list) or len(anchor)!=2: bad("动画锚点需要[x,y]。")
        ax,ay=[number(v,"锚点",-8192,8192) for v in anchor]
        scene='[gd_scene load_steps=3 format=3]\n\n[ext_resource type="SpriteFrames" path="res://animation.tres" id="1"]\n'+\
              '[ext_resource type="Script" path="res://event_player.gd" id="2"]\n\n[node name="ArtPreview" type="Node2D"]\n'+\
              '\n[node name="Asset" type="AnimatedSprite2D" parent="."]\n'+\
              f'position = Vector2({vw/2}, {vh/2})\ncentered = false\noffset = Vector2({-ax}, {-ay})\n'+\
              'sprite_frames = ExtResource("1")\nscript = ExtResource("2")\n'+\
              'autoplay = '+_godot_string(clips[0].get("id","default"))+'\n'
    elif kind=="tilemap":
        if "tiled/tiles.png" not in inputs: bad("地图图集依赖缺失。")
        files["terrain_player.gd"]=_TERRAIN_PLAYER.encode("utf-8")
        scene='[gd_scene load_steps=2 format=3]\n\n[ext_resource type="Script" path="res://terrain_player.gd" id="1"]\n'+\
              '\n[node name="ArtPreview" type="Node2D"]\nscript = ExtResource("1")\n'
    elif kind=="parallax":
        for layer in manifest.get("layers",[]):
            if layer.get("file") not in inputs: bad("视差图层依赖缺失。")
        files["parallax_player.gd"]=_PARALLAX_PLAYER.encode("utf-8")
        scene='[gd_scene load_steps=2 format=3]\n\n[ext_resource type="Script" path="res://parallax_player.gd" id="1"]\n'+\
              '\n[node name="ArtPreview" type="Node2D"]\nscript = ExtResource("1")\n'
    elif kind=="ui":
        states=manifest.get("states",[])
        margins=manifest.get("texture_margins",[0,0,0,0])
        contents=manifest.get("content_margins",margins)
        if not states: bad("UI清单没有状态。")
        resources=[]
        for state in states:
            file=portable(state["file"])
            if file not in inputs: bad("UI状态源缺失。")
            rid=state["state"]
            path="ui/"+rid+".tres"
            resource='[gd_resource type="StyleBoxTexture" load_steps=2 format=3]\n\n'+\
                     '[ext_resource type="Texture2D" path='+_godot_string("res://asset/"+file)+' id="1"]\n\n[resource]\ntexture = ExtResource("1")\n'
            for direction,texture,content in zip(("left","top","right","bottom"),margins,contents):
                resource+=f'texture_margin_{direction} = {float(texture)}\ncontent_margin_{direction} = {float(content)}\n'
            files[path]=resource.encode("utf-8");resources.append((rid,path))
        ext='\n'.join('[ext_resource type="StyleBox" path='+_godot_string("res://"+p)+f' id="{i}"]' for i,(s,p) in enumerate(resources,1))
        scene=f'[gd_scene load_steps={len(resources)+1} format=3]\n\n'+ext+\
              '\n\n[node name="ArtPreview" type="Control"]\nlayout_mode = 3\nanchors_preset = 15\nanchor_right = 1.0\nanchor_bottom = 1.0\n'
        sizes=manifest.get("target_sizes",[[w,h]])
        top=24
        for index,(bw,bh) in enumerate(sizes[:3]):
            scene+=f'\n[node name="Example{index}" type="Button" parent="."]\noffset_left = 24.0\noffset_top = {float(top)}\n'+\
                   f'offset_right = {float(24+bw)}\noffset_bottom = {float(top+bh)}\ntext = {_godot_string(("Use","Interact","Return")[index])}\n'
            mapped=set()
            for i,(state,path) in enumerate(resources,1):
                if state=="default": state="normal"
                if state in ("normal","hover","pressed","disabled","focus"):
                    scene+=f'theme_override_styles/{state} = ExtResource("{i}")\n';mapped.add(state)
            if "normal" not in mapped: scene+='theme_override_styles/normal = ExtResource("1")\n'
            top+=bh+16
        notes.append("所有状态资源可重用；焦点输入与文本布局由游戏UI消费方另验。")
    else:
        primary=portable(manifest.get("primary_file","primary.png"))
        if primary not in inputs: bad("导出缺少主预览或静态图。")
        with image(inputs,primary) as im: pass
        primary=engine_manifest.get("primary_file",primary)
        scene='[gd_scene load_steps=2 format=3]\n\n[ext_resource type="Texture2D" path='+_godot_string("res://asset/"+primary)+' id="1"]\n'+\
              '\n[node name="ArtPreview" type="Node2D"]\n\n[node name="Asset" type="Sprite2D" parent="."]\n'+\
              f'position = Vector2({vw/2}, {vh/2})\ntexture = ExtResource("1")\n'
    if params.get("pixel",False): scene+='texture_filter = 1\n'
    files["preview.tscn"]=scene.encode("utf-8")
    files["project.godot"]=(f'config_version=5\n\n[application]\nconfig/name={_godot_string(title)}\nrun/main_scene="res://preview.tscn"\n'+
        f'\n[display]\nwindow/size/viewport_width={vw}\nwindow/size/viewport_height={vh}\n'+
        '\n[rendering]\nrenderer/rendering_method="gl_compatibility"\nrenderer/rendering_method.mobile="gl_compatibility"\n').encode("utf-8")
    checks={"format":"Godot 4.x","kind":kind,"static_import_validated":False,"notes":notes,
            "files":[{"path":name,"sha256":fingerprint(data)} for name,data in sorted(files.items())]}
    files["export-manifest.json"]=json_bytes(checks)
    files["godot-project.zip"]=_zip(files)
    primary=manifest.get("primary_file","primary.png")
    preview=inputs.get(primary)
    if preview is None:
        candidate=next((k for k in inputs if k.endswith(".png")),None)
        if candidate: preview=inputs[candidate]
    if preview is None: bad("导出没有可核对的图片。")
    files["result.png"]=preview
    return files,{"kind":"godot-project","width":w,"height":h,"primary_file":"result.png",
                  "project_file":"project.godot","package_file":"godot-project.zip","engine_validation":"not_run",
                  "source_kind":kind,"limitations":notes}


_EXPORT={"source.checkout@1":("可编辑源签出",["source files..."],source_bundle),
         "source.verify_return@1":("外部改稿导回检查",["edited source files..."],verify_roundtrip),
         "export.godot@1":("Godot固定资源工程",["production files..."],godot_export)}


def export_methods():
    return [{"id":key,"title":title,"input_roles":roles,"available":True,"execution":"local","generative":False}
            for key,(title,roles,fn) in _EXPORT.items()]


def export_dispatch(method,inputs,params):
    return _EXPORT[method][2](inputs,params) if method in _EXPORT else None
