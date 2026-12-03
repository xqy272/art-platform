"""Pure, bounded 2D production methods for the shared work executor.

This registry describes actual offline transformations, not generative models.
Source inputs and editable recipes accompany every result.
"""
from __future__ import annotations

from io import BytesIO
from PIL import Image, ImageChops, ImageEnhance

from .pipeline_common import (
    PipelineResult, bad, color, fields, finish, frame_delays, image, integer,
    fingerprint, json_bytes, number, png, portable, sequence_files, size, text, validate_sequence,
)


def resize(inputs, params):
    fields(params, ("width", "height", "sampling"), ("width", "height"))
    im = image(inputs)
    width, height = size(params)
    sampling = params.get("sampling", "lanczos")
    if sampling not in ("nearest", "lanczos"):
        bad("采样仅支持nearest或lanczos。")
    result = im.resize((width, height), Image.Resampling.NEAREST if sampling == "nearest" else Image.Resampling.LANCZOS)
    return {"result.png": png(result)}, {"kind": "image", "width": width, "height": height,
                                        "primary_file": "result.png", "sampling": sampling}


def canvas(inputs, params):
    fields(params, ("width", "height", "fit"), ("width", "height"))
    source = image(inputs)
    width, height = size(params)
    fit = params.get("fit", "contain")
    if fit not in ("contain", "pad"):
        bad("画布适配支持等比缩放并留白，或只扩展画布。")
    if fit == "pad" and (width < source.width or height < source.height):
        bad("只扩展画布不能裁掉原图；请选择等比适配或明确裁切。")
    ratio = min(width / source.width, height / source.height, 1.0) if fit == "contain" else 1.0
    target = (max(1, min(width, round(source.width * ratio))),
              max(1, min(height, round(source.height * ratio))))
    adjusted = source if target == source.size else source.resize(target, Image.Resampling.LANCZOS)
    offset = ((width - target[0]) // 2, (height - target[1]) // 2)
    result = Image.new("RGBA", (width, height))
    result.paste(adjusted, offset)  # No alpha mask: also preserve hidden RGBA.
    return {"result.png": png(result)}, {"kind": "image", "width": width, "height": height,
        "primary_file": "result.png", "canvas": {"fit": fit, "source_size": list(source.size),
        "content_size": list(target), "offset": list(offset), "preserved_aspect": True}}


def adjust(inputs, params):
    fields(params, ("brightness", "contrast", "saturation", "tint", "replace"))
    original = image(inputs)
    alpha = original.getchannel("A")
    im = original.convert("RGB")
    for key, cls in (("brightness", ImageEnhance.Brightness), ("contrast", ImageEnhance.Contrast),
                     ("saturation", ImageEnhance.Color)):
        if key in params:
            im = cls(im).enhance(number(params[key], key, 0, 4))
    if "tint" in params:
        tint = color(params["tint"])
        im = ImageChops.multiply(im, Image.new("RGB", im.size, tint[:3]))
    im = im.convert("RGBA")
    im.putalpha(alpha)
    replacements = params.get("replace", {})
    if not isinstance(replacements, dict) or len(replacements) > 256:
        bad("颜色替换最多256项。")
    mapping = {color(a): color(b) for a, b in replacements.items()}
    if mapping:
        for y in range(0, im.height, 64):
            stripe = im.crop((0, y, im.width, min(y+64, im.height)))
            stripe.putdata([mapping.get(pixel, pixel) for pixel in stripe.get_flattened_data()])
            im.paste(stripe,(0,y))
    return {"result.png": png(im)}, {"kind": "image", "width": im.width, "height": im.height,
                                     "primary_file": "result.png", "alpha_preserved": not bool(mapping)}


def masked_composite(inputs, params):
    fields(params, ())
    base, edited, mask = image(inputs, "source"), image(inputs, "edited"), image(inputs, "mask")
    if base.size != edited.size or base.size != mask.size:
        bad("底图、重绘和可写蒙版必须使用同一画布。")
    r,g,b,a = mask.split()
    if ImageChops.difference(r,g).getbbox() or ImageChops.difference(r,b).getbbox() or a.getextrema() != (255,255):
        bad("可写蒙版必须是完全不透明的灰度图：黑色保持、白色可写。")
    result = Image.composite(edited, base, r)
    preserved = r.histogram()[0]
    # Pillow composite copies the complete RGBA pixel for mask=0, including RGB
    # behind transparent alpha; there is no premultiplication or resize here.
    return {"result.png": png(result), "uncomposited.png": inputs["edited"], "writable-mask.png": inputs["mask"]}, {
        "kind": "image", "width": base.width, "height": base.height, "primary_file": "result.png",
        "hard_preserved_pixels": preserved, "mask_semantics": "black=keep RGBA, white=write, gray=blend",
    }


def pixelize(inputs, params):
    fields(params, ("width", "height", "palette", "alpha_threshold"), ("width", "height", "palette"))
    im = image(inputs)
    target = size(params)
    palette = params["palette"]
    if not isinstance(palette, list) or not 1 <= len(palette) <= 256:
        bad("像素处理需要1至256种明确色板颜色。")
    colors = [color(c) for c in palette]
    if any(c[3] != 255 for c in colors):
        bad("色板仅使用不透明RGB颜色；透明阈值单独设置。")
    threshold = integer(params.get("alpha_threshold", 128), "透明阈值", 0, 255)
    im = im.resize(target, Image.Resampling.NEAREST)
    palette_im = Image.new("P",(1,1))
    palette_im.putpalette([channel for item in colors + [colors[-1]]*(256-len(colors)) for channel in item[:3]])
    alpha = im.getchannel("A").point(lambda a: 255 if a and a >= threshold else 0)
    mapped = im.convert("RGB").quantize(palette=palette_im,dither=Image.Dither.NONE).convert("RGBA")
    im = Image.composite(mapped,Image.new("RGBA",mapped.size),alpha)
    return {"result.png": png(im), "palette.json": json_bytes(palette)}, {
        "kind": "image", "width": im.width, "height": im.height, "primary_file": "result.png",
        "pixel_grid": [1, 1], "palette": palette, "alpha_threshold": threshold,
        "limitations": ["这是显式最近邻缩放与色板映射，不代表原生像素生成或人工像素精修已完成。"],
    }


def chroma(inputs, params):
    fields(params, ("key", "threshold", "softness", "despill"))
    im = image(inputs)
    kind = params.get("key", "green")
    if kind not in ("green", "white"):
        bad("去底只支持green和white；真实同色内容应提供protect蒙版。")
    threshold = integer(params.get("threshold", 60), "去底阈值", 1, 254)
    softness = integer(params.get("softness", 30), "边缘宽度", 1, 128)
    despill = number(params.get("despill", 1), "去溢色强度", 0, 1)
    protected = image(inputs, "protect").convert("L") if "protect" in inputs else Image.new("L", im.size)
    if protected.size != im.size:
        bad("保护蒙版需要与原图同尺寸。")
    cut = threshold if kind == "green" else 255 - threshold
    for y in range(0,im.height,64):
        bounds=(0,y,im.width,min(y+64,im.height))
        stripe = im.crop(bounds)
        pixels=[]
        for (r, g, b, a), preserve in zip(stripe.get_flattened_data(), protected.crop(bounds).get_flattened_data()):
            if preserve:
                pixels.append((r,g,b,a));continue
            score = g - max(r, b) if kind == "green" else min(r, g, b)
            opacity = min(a, max(0, min(255, round((cut - score) * 255 / softness))))
            if kind == "green" and g > max(r, b): g = max(0, round(g - (g - max(r, b)) * despill))
            pixels.append((r, g, b, opacity) if opacity else (0, 0, 0, 0))
        stripe.putdata(pixels);im.paste(stripe,(0,y))
    return {"result.png": png(im)}, {"kind": "image", "width": im.width, "height": im.height,
        "primary_file": "result.png", "protected_pixels": im.width*im.height-protected.histogram()[0],
        "limitations": ["色键无法判断真实同色与背景；合法同色必须显式保护。"], "key": kind}


def sequence(inputs, params):
    fields(params, ("frames", "durations_ms", "target_duration_ms", "select", "loop", "anchor", "events"),
           ("frames", "durations_ms"))
    names = params["frames"]
    if not isinstance(names, list) or not names or len(names) > 240 or not all(isinstance(n, str) for n in names):
        bad("序列需要1至240个输入帧名称。")
    images = [image(inputs, name) for name in names]
    durations = params["durations_ms"]
    validate_sequence(images, durations)
    selected = params.get("select", list(range(len(images))))
    if not isinstance(selected, list) or not selected or len(selected) > 240:
        bad("选帧需要非空的帧索引列表。")
    for index in selected:
        integer(index, "所选帧", 0, len(images) - 1)
    if selected != sorted(set(selected)):
        bad("选帧需要不重复且递增，避免隐式打乱动作和事件。")
    images, durations = [images[i] for i in selected], [durations[i] for i in selected]
    if "target_duration_ms" in params:
        durations = frame_delays(durations, params["target_duration_ms"])
    event_list = params.get("events", [])
    if not isinstance(event_list, list):
        bad("事件必须是列表。")
    # Events use source-frame indices and are mapped only if their frame survives.
    mapped_events, omitted = [], []
    for item in event_list:
        fields(item, ("name", "frame", "payload"), ("name", "frame"))
        original = integer(item["frame"], "事件原帧", 0, len(names) - 1)
        if original in selected:
            mapped_events.append({**item, "frame": selected.index(original)})
        else:
            omitted.append(item)
    files, metadata = sequence_files(images, durations, loop=params.get("loop", True), anchor=params.get("anchor"),
                                     event_list=mapped_events)
    # A timing/selection operation must not re-encode untouched frame files.
    for frame, index in zip(metadata["frames"], selected):
        files[frame["file"]] = inputs[names[index]]
        frame["sha256"] = fingerprint(inputs[names[index]])
    metadata.update(source_indices=selected, omitted_events=omitted)
    return files, metadata


def sprite_sheet(inputs, params):
    fields(params, ("cell_width", "cell_height", "count", "durations_ms", "columns", "loop", "anchor", "events", "frames"))
    if "frames" in params:
        selected = params["frames"]
        if not isinstance(selected, list) or not selected or len(selected) > 240:
            bad("打包需要1至240个输入帧。")
        images = [image(inputs, name) for name in selected]
    else:
        im = image(inputs)
        cw = integer(params.get("cell_width"), "单元宽", 1)
        ch = integer(params.get("cell_height"), "单元高", 1)
        if im.width % cw or im.height % ch:
            bad("精灵表尺寸必须是单元尺寸的整数倍。")
        count = integer(params.get("count", im.width // cw * (im.height // ch)), "帧数", 1, 240)
        if count > im.width // cw * (im.height // ch):
            bad("帧数超出精灵表。")
        cols = im.width // cw
        images = [im.crop(((i % cols)*cw, (i//cols)*ch, (i % cols+1)*cw, (i//cols+1)*ch)) for i in range(count)]
    durations = params.get("durations_ms", [100]*len(images))
    files, metadata = sequence_files(images, durations, loop=params.get("loop", True), anchor=params.get("anchor"),
                                     event_list=params.get("events"))
    cols = integer(params.get("columns", min(8, len(images))), "表列数", 1, 64)
    cw, ch = images[0].size
    rows = (len(images) + cols - 1)//cols
    if cw*cols > 8192 or ch*rows > 8192 or cw*cols*ch*rows > 64_000_000:
        bad("精灵表超过8192边长或6400万像素。")
    sheet = Image.new("RGBA", (cw*cols, ch*rows))
    for index, frame in enumerate(images):
        sheet.paste(frame, ((index%cols)*cw, (index//cols)*ch))
    files["sheet.png"] = png(sheet)
    metadata["sheet"] = {"file": "sheet.png", "columns": cols, "rows": rows, "cell": [cw, ch], "count": len(images)}
    return files, metadata


from .action_sheet import prepare_existing as prepare_action_sheet


_METHODS = {
    "local.canvas@1": ("等比适配画布", ["source"], canvas, {"width": "integer", "height": "integer", "fit": "contain|pad"}),
    "local.resize@1": ("尺寸与采样", ["source"], resize, {"width": "integer", "height": "integer", "sampling": "nearest|lanczos"}),
    "local.adjust@1": ("调色与精确换色", ["source"], adjust, {"brightness": "number", "contrast": "number", "saturation": "number", "tint": "#RRGGBB", "replace": "color map"}),
    "local.masked_composite@1": ("蒙版重绘合成与硬保留", ["source", "edited", "mask"], masked_composite, {}),
    "local.pixelize@1": ("最近邻与显式色板", ["source"], pixelize, {"width": "integer", "height": "integer", "palette": "colors[]"}),
    "local.chroma@1": ("去底与去溢色", ["source", "protect?"], chroma, {"key": "green|white", "threshold": "integer", "softness": "integer", "despill": "number"}),
    "sequence.edit@1": ("序列选帧、时序与事件", ["frames..."], sequence, {"frames": "input keys[]", "durations_ms": "integer[]", "target_duration_ms": "integer", "select": "integer[]", "loop": "boolean", "anchor": "[x,y]", "events": "events[]"}),
    "sequence.sheet@1": ("精灵表拆分与打包", ["source or frames..."], sprite_sheet, {"cell_width": "integer", "cell_height": "integer", "count": "integer", "columns": "integer", "durations_ms": "integer[]"}),
    "sequence.action_sheet@1": ("动作表去底并生成动画", ["source"], prepare_action_sheet, {"fps":"integer", "count":"integer"}),
}


def methods():
    """Discover methods without reading credentials or making remote requests."""
    result = [{"id": key, "title": title, "input_roles": roles, "parameters": schema,
               "available": True, "execution": "local", "generative": False}
              for key, (title, roles, fn, schema) in _METHODS.items()]
    from .pipeline_scene import scene_methods
    from .pipeline_rig import rig_methods
    from .pipeline_export import export_methods
    from .pipeline_video import video_method
    from .pipeline_effekseer import method as effect_method
    from .pipeline_catalog import schema_for, DESCRIPTIONS
    effect=effect_method()
    revise={**effect,"id":"vfx.effekseer_revise@1","title":"Effekseer按阶段返工","input_roles":["previous production files..."]}
    result += scene_methods() + rig_methods() + export_methods() + [video_method(), effect, revise]
    result += [{"id":key,"title":title,"input_roles":roles,"available":True,"execution":"local","generative":False}
               for key,title,roles in (("local.refine@1","按明确范围精修",["source","edited?","mask?"]),
                                        ("source.aseprite_import@1","导回ASE可编辑源",["source"]),
                                        ("source.aseprite_export@1","签出原生ASE可编辑源",["cel PNGs..."]),
                                        ("source.tiled_import@1","导回Tiled地图和图集",["map.tmj","terrain.tsj","tiles.png"]))]
    for item in result:
        item.update(name=item["title"], description=DESCRIPTIONS[item["id"]], params_schema=schema_for(item["id"]),
                    status="available" if item["available"] else "dependency_missing")
    return result


def execute(method: str, inputs: dict[str, bytes], params: dict) -> PipelineResult:
    if not isinstance(inputs, dict) or not isinstance(params, dict):
        bad("工序需要输入文件表和参数对象。")
    if len(inputs) > 4096:
        bad("单次工序最多4096个文件；请分组处理更大的源工程。")
    if sum(len(v) for v in inputs.values() if isinstance(v, bytes)) > 256 * 1024 * 1024:
        bad("单次素材输入最多256MiB。")
    for name, content in inputs.items():
        portable(name)
        if not isinstance(content, bytes): bad("每项媒体输入必须是文件字节。")
    from .pipeline_catalog import validate_params
    validate_params(method,params)
    if method == "local.refine@1":
        from .pipeline_refine import refine
        return finish(method, inputs, params, *refine(inputs, params))
    if method == "video.extract@1":
        from .pipeline_video import extract
        return finish(method, inputs, params, *extract(inputs, params))
    if method == "vfx.effekseer@1":
        from .pipeline_effekseer import render
        return finish(method, inputs, params, *render(inputs, params))
    if method == "vfx.effekseer_revise@1":
        from .pipeline_effekseer import revise
        return finish(method, inputs, params, *revise(inputs, params))
    if method in ("source.aseprite_import@1","source.aseprite_export@1"):
        from .pipeline_aseprite import import_aseprite, export_aseprite
        action=import_aseprite if method=="source.aseprite_import@1" else export_aseprite
        return finish(method,inputs,params,*action(inputs,params))
    if method == "source.tiled_import@1":
        from .pipeline_tiled import import_tiled
        return finish(method,inputs,params,*import_tiled(inputs,params))
    if method in _METHODS:
        files, metadata = _METHODS[method][2](inputs, params)
    else:
        from .pipeline_scene import scene_dispatch
        from .pipeline_rig import rig_dispatch
        from .pipeline_export import export_dispatch
        result = scene_dispatch(method, inputs, params) or rig_dispatch(method, inputs, params) or export_dispatch(method, inputs, params)
        if result is None:
            bad("该媒体制作方法不存在。", "method_unavailable")
        files, metadata = result
    return finish(method, inputs, params, files, metadata)
