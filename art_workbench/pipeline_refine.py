"""Typed, bounded edits that preserve untouched media bytes and original sources."""
from __future__ import annotations

from copy import deepcopy
from io import BytesIO
import json

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .pipeline_common import bad, fields, fingerprint, image, integer, json_bytes, png, sequence_files

METHOD = "local.refine@1"


def _region(im, scope):
    from .media import crop_rect
    rect = scope.get("region", {"x": 0, "y": 0, "width": im.width, "height": im.height})
    rect = crop_rect(rect, *im.size)
    mask = Image.new("L", im.size, 0)
    draw = ImageDraw.Draw(mask)
    x, y, w, h = (rect[k] for k in ("x", "y", "width", "height"))
    draw.rectangle((x, y, x + w - 1, y + h - 1), fill=255)
    feather = integer(scope.get("feather", 0), "选区内部羽化", 0, 64)
    if feather:
        mask = ImageChops.multiply(mask.filter(ImageFilter.GaussianBlur(feather / 2)), mask)
    return mask


def _modify(raw, operation, settings, scope, inputs):
    from .pipeline_media import execute
    source = image({"source": raw})
    if operation == "replace":
        edited = image(inputs, "edited")
        if edited.size != source.size:
            bad("替换图与底稿须在同一画布；先明确对齐，不能隐式缩放。", "refinement_canvas_mismatch")
        changed = png(edited)
    elif operation == "retime":
        return raw
    elif operation in ("adjust", "chroma", "pixelize"):
        candidate = execute("local." + operation + "@1", {"source": raw}, settings)
        changed = candidate.files[candidate.metadata["primary_file"]]
    else:
        bad("此范围支持调色、替换、去底、色板或时长。", "refinement_operation_unsupported")
    edited = image({"source": changed})
    if edited.size != source.size:
        bad("选区加工不能改画布；像素化先使用与基底相同的尺寸。")
    mask = _region(source, scope)
    if "mask" in inputs:
        extra = image(inputs, "mask").convert("L")
        if extra.size != source.size:
            bad("可写蒙版须与底稿同尺寸。")
        mask = ImageChops.multiply(mask, extra)
    result = Image.composite(edited, source, mask)
    # Full RGBA comparison includes hidden RGB under alpha=0.
    protected = ImageChops.invert(mask.point(lambda v: 255 if v else 0))
    for original, actual in zip(source.split(), result.split()):
        if ImageChops.multiply(ImageChops.difference(original, actual), protected).getbbox():
            bad("保护区 RGBA 检查失败。", "preserved_region_changed")
    return png(result)


def _sequence(files, metadata, scope, operation, settings, inputs, prefix=""):
    frames = metadata.get("frames", [])
    if not isinstance(frames, list) or not frames:
        bad("此版本没有可验证的帧，先抽帧或导回原生源。", "refinement_frames_missing")
    first = integer(scope.get("first", 1), "开始帧（从1计）", 1, len(frames))
    last = integer(scope.get("last", len(frames)), "结束帧（含该帧）", first, len(frames))
    replacements = {key for key in inputs if key.startswith("edited_") and key.removeprefix("edited_").isdigit()}
    if replacements and (operation != "replace" or "edited" in inputs or replacements != {f"edited_{i}" for i in range(first,last+1)}):
        bad("请为选中帧段的每一帧提供同画布的图片，依次使用 edited_帧号。", "replacement_frames_incomplete")
    changed, durations, frame_bytes = [], [], []
    for index, frame in enumerate(frames, 1):
        raw = files[frame["file"]]
        if first <= index <= last:
            frame_inputs = {**inputs, "edited": inputs[f"edited_{index}"]} if replacements else inputs
            raw = _modify(raw, operation, settings, scope, frame_inputs)
        changed.append(image({"source": raw}))
        frame_bytes.append(raw)
        durations.append(integer(settings.get("duration_ms", frame["duration_ms"]), "帧时长", 11, 30000)
                         if operation == "retime" and first <= index <= last else frame["duration_ms"])
    events = [{k: e[k] for k in ("name", "frame", "payload") if k in e} for e in metadata.get("events", [])]
    generated, updated = sequence_files(changed, durations, prefix=prefix,
        loop=metadata.get("playback") == "loop", anchor=metadata.get("anchor"), event_list=events)
    for index, frame in enumerate(frames, 1):
        target = updated["frames"][index - 1]
        # Keep stable original frame paths and source timestamps.
        raw = frame_bytes[index - 1]
        generated.pop(target["file"], None)
        generated[frame["file"]] = raw
        target.update({k: v for k, v in frame.items() if k not in ("duration_ms", "sha256")})
        target["sha256"] = fingerprint(raw)
    updated["primary_file"] = updated["frames"][0]["file"]
    return generated, {**metadata, **updated}


def refine(inputs, params):
    fields(params, ("operation", "scope", "settings"), ("operation", "scope", "settings"))
    scope, settings, operation = params["scope"], params["settings"], params["operation"]
    if not isinstance(scope, dict) or not isinstance(settings, dict):
        bad("精修需要明确的类型范围和参数。")
    fields(scope, ("kind", "region", "feather", "first", "last", "clip_id", "state", "layer_id", "stage_id", "cells"), ("kind",))
    original = json.loads(inputs.get("source.metadata.json", b"{}"))
    kind = original.get("kind", "image")
    files = {k: v for k, v in inputs.items() if k not in ("source", "edited", "mask") and not k.endswith(".metadata.json")}
    files = {k: v for k, v in files.items() if not k.startswith(("edited/", "mask/", "edited_"))}
    if scope["kind"] == "image":
        if kind not in ("image", "pixel", "pixel_image"):
            bad("请使用媒体对应的范围，不能将合成预览当作整份可编辑作品。")
        if operation == "retime":
            bad("静态图片没有帧时长。")
        if operation in ("crop", "resize"):
            from .pipeline_media import execute
            if "region" in scope or "feather" in scope:
                bad("裁切或缩放使用明确参数，不同时套用局部加工选区。")
            if operation == "crop":
                from .media import crop_png
                output = crop_png(inputs["source"], settings)
            else:
                result = execute("local.resize@1", {"source": inputs["source"]}, settings)
                output = result.files[result.metadata["primary_file"]]
        else:
            output = _modify(inputs["source"], operation, settings, scope, inputs)
        with Image.open(BytesIO(output)) as im:
            metadata = {"kind": "image", "width": im.width, "height": im.height, "primary_file": "result.png"}
        if operation == "pixelize" and "region" not in scope:
            metadata.update(pixel=True, palette=settings.get("palette", []))
        files["result.png"] = output
    elif scope["kind"] == "frames" and kind in ("sequence", "rig"):
        generated, metadata = _sequence(files, original, scope, operation, settings, inputs)
        files.update(generated)
    elif scope["kind"] == "clip" and kind == "character":
        metadata = deepcopy(original)
        selected = next((c for c in metadata["clips"] if c["id"] == scope.get("clip_id")), None)
        if not selected:
            bad("没有找到此版本的动作/方向槽位。")
        generated, updated = _sequence(files, selected, scope, operation, settings, inputs, "clips/" + selected["id"] + "/")
        files.update(generated)
        metadata["clips"] = [updated if c["id"] == selected["id"] else c for c in metadata["clips"]]
        files["character.json"] = json_bytes({"identity": metadata["identity"], "clips": metadata["clips"],
                                            "asymmetric": metadata.get("asymmetric", True)})
        files["result.png"] = files[metadata["clips"][0]["primary_file"]]
    elif scope["kind"] == "state" and kind == "ui":
        from .pipeline_scene import nine_slice
        states = original["states"]
        chosen = next((s for s in states if s["state"] == scope.get("state")), None)
        if not chosen:
            bad("没有找到这份 UI 的指定状态。")
        ports = {s["state"]: files[s["file"]] for s in states}
        ports[chosen["state"]] = _modify(ports[chosen["state"]], operation, settings, scope, inputs)
        generated, metadata = nine_slice(ports, {"states": {name: name for name in ports},
            "margins": original["texture_margins"], "content_margins": original["content_margins"],
            "sizes": original["target_sizes"], "sampling": original["sampling"]})
        for state in states:
            if state["state"] != chosen["state"]:
                for name in [state["file"], *state["previews"]]:
                    generated[name] = files[name]
        files.update(generated)
    elif scope["kind"] == "layer" and kind == "parallax":
        from .pipeline_scene import parallax
        chosen = next((s for s in original["layers"] if s["id"] == scope.get("layer_id")), None)
        if not chosen:
            bad("没有找到指定视差层。")
        ports = {s["id"]: files[s["file"]] for s in original["layers"]}
        ports[chosen["id"]] = _modify(ports[chosen["id"]], operation, settings, scope, inputs)
        entries = [{k: v for k, v in layer.items() if k not in ("file", "uncovered_camera_endpoints")}
                   for layer in original["layers"]]
        for entry in entries:
            entry["input"] = entry["id"]
        generated, metadata = parallax(ports, {"width": original["width"], "height": original["height"],
                                              "layers": entries, "camera": original["camera"], "camera_end": original["camera_end"]})
        files.update(generated)
    elif scope["kind"] == "stage" and kind == "effect" and operation == "stage_recipe":
        from .pipeline_scene import vfx
        recipe = deepcopy(original.get("refined_procedural_recipe") or json.loads(files.get("recipe.json", b"{}")).get("params", {}))
        selected = next((stage for stage in recipe.get("stages", []) if stage["id"] == scope.get("stage_id")), None)
        if selected is None or original.get("renderer") != "bounded-pillow-vfx@1":
            bad("此特效请用对应原生阶段工序或专业源返工。", "refinement_native_stage_required")
        fields(settings, ("color", "scale", "x", "y", "peak", "seed"))
        selected.update(settings)
        generated, metadata = vfx({}, recipe)
        for stage in original["stages"]:
            if stage["id"] != scope["stage_id"]:
                for name in stage["frames"]:
                    if generated[name] != files[name]:
                        bad("未修改阶段发生变化。", "preserved_stage_changed")
        files.update(generated)
        metadata["refined_procedural_recipe"] = recipe
    elif scope["kind"] == "cells" and kind == "tilemap" and operation == "paint_cells":
        from .pipeline_tiled import import_tiled
        from .pipeline_scene import tilemap
        layers = deepcopy(original["map_layers"])
        selected = next((layer for layer in layers if layer["id"] == scope.get("layer_id")), None)
        if selected is None:
            bad("没有找到指定地块层。")
        cells = scope.get("cells")
        if not isinstance(cells, list) or not 1 <= len(cells) <= 4096:
            bad("一次地图精修需选定 1–4096 个单元。")
        for cell in cells:
            fields(cell, ("x", "y", "tile"), ("x", "y", "tile"))
            y = integer(cell["y"], "单元Y", 0, len(selected["grid"]) - 1)
            x = integer(cell["x"], "单元X", 0, len(selected["grid"][0]) - 1)
            selected["grid"][y][x] = integer(cell["tile"], "地块索引", -1, 65534)
        objects = [{k: v for k, v in o.items() if k in ("name", "x", "y", "width", "height")} | {"role": o["type"]}
                   for o in original.get("map_objects", [])]
        professional = original.get("professional_source") or original.get("tiled_map")
        if isinstance(professional, str) and professional in files:
            from pathlib import PurePosixPath
            map_path = PurePosixPath(professional)
            native = json.loads(files[professional])
            native_layers = [l for l in native["layers"] if l.get("type") == "tilelayer"]
            index = next(i for i, layer in enumerate(layers) if layer["id"] == selected["id"])
            native_layers[index]["data"] = [tile + 1 for line in selected["grid"] for tile in line]
            ts_path = str(map_path.with_name(native["tilesets"][0]["source"]))
            atlas_path = str(map_path.with_name(json.loads(files[ts_path])["image"]))
            generated, metadata = import_tiled({professional: json_bytes(native), ts_path: files[ts_path], atlas_path: files[atlas_path]},
                {"map_key": professional, "tileset_key": ts_path, "atlas_key": atlas_path})
            if generated.get("terrain-wang-projection.json") and metadata["wang_projection"]["overlap_conflicts"]:
                bad("更改后的地图出现 Wang 边角冲突，请修正单元；原图保持。", "terrain_adjacency_mismatch")
        else:
            generated, metadata = tilemap({"source": files["tiled/tiles.png"]}, {
                "grid": layers[0]["grid"], "tile_width": original["tile_size"][0], "tile_height": original["tile_size"][1],
                "overlays": layers[1:], "collision_ids": original["collision_ids"], "collision_polygons": original["collision_polygons"],
                "objects": objects, "edges": original["edge_rules"]})
        files.update(generated)
    else:
        bad("此版本与所选精修范围不匹配，原件仍可查。", "refinement_scope_mismatch")
    if original.get("professional_source") and scope["kind"] != "cells":
        metadata["original_professional_source"] = original["professional_source"]
        metadata["professional_source_matches_render"] = False
        metadata.pop("professional_source", None)
        metadata.setdefault("limitations", []).append("原生源保留为原始依据；此候选的可编辑修改在 refinement.json，需原生编辑时从工作副本再导回。")
    changed_names = [name for name in files if name not in inputs or files[name] != inputs[name]]
    untouched = {name: fingerprint(raw) for name, raw in files.items() if name in inputs and files[name] == inputs[name]}
    metadata["refinement"] = {"scope": scope, "operation": operation, "changed_files": changed_names,
                              "unchanged_files": untouched, "artistic_review": "pending"}
    files["refinement.json"] = json_bytes(params)
    return files, metadata
