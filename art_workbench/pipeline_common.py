"""Bounded media primitives shared by offline production methods.

Inputs and outputs are bytes with portable names. This module never reads a
user-supplied path or launches executable content from a project.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from io import BytesIO
import hashlib
import json
import math
from pathlib import PurePosixPath
import re
from PIL import Image

from .errors import WorkbenchError
from .media import open_png

MAX_FRAMES = 240
MAX_SEQUENCE_PIXELS = 64_000_000
MAX_DIMENSION = 4096


@dataclass(frozen=True)
class PipelineResult:
    files: dict[str, bytes]
    metadata: dict

    @property
    def primary_file(self) -> str:
        return self.metadata.get("primary_file", "result.png")


def bad(message, code="invalid_pipeline_input"):
    raise WorkbenchError(422, code, message)


def integer(value, name, minimum=0, maximum=MAX_DIMENSION):
    if type(value) is not int or not minimum <= value <= maximum:
        bad(f"{name}需要 {minimum} 至 {maximum} 的整数。")
    return value


def number(value, name, minimum=-10000, maximum=10000):
    if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)) or not minimum <= value <= maximum:
        bad(f"{name}需要 {minimum} 至 {maximum} 的有限数值。")
    return value


def text(value, name, limit=120):
    if not isinstance(value, str) or not value or len(value) > limit or any(ord(c) < 32 or 0xD800<=ord(c)<=0xDFFF for c in value):
        bad(f"{name}需要不超过 {limit} 字符的名称。")
    return value


def slug(value, name="标识"):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", value):
        bad(f"{name}只允许字母、数字、短横线和下划线，最多64字符。")
    return value


def portable(name):
    if not isinstance(name, str) or len(name) > 200 or "\\" in name or ":" in name or "\x00" in name:
        bad("媒体文件名必须是安全的相对路径。")
    path = PurePosixPath(name)
    reserved={"CON","PRN","AUX","NUL",*("COM"+str(i) for i in range(1,10)),*("LPT"+str(i) for i in range(1,10))}
    if (path.is_absolute() or any(p in ("", ".", "..") or p.endswith((" ",".")) or p.split(".")[0].upper() in reserved
                                  or any(ord(c)<32 or 0xD800<=ord(c)<=0xDFFF for c in p) for p in path.parts) or str(path) != name):
        bad("媒体文件名必须是安全的相对路径。")
    return name


def fields(params, allowed, required=()):
    if not isinstance(params, dict) or set(params) - set(allowed) or set(required) - set(params):
        bad("工序参数存在缺失或未知字段。")


def color(value, name="颜色"):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", value):
        bad(f"{name}需要 #RRGGBB 或 #RRGGBBAA。")
    raw = bytes.fromhex(value[1:])
    return tuple(raw) if len(raw) == 4 else (*raw, 255)


def image(inputs, key="source"):
    if key not in inputs or not isinstance(inputs[key], bytes):
        bad(f"缺少输入图片：{key}")
    return open_png(inputs[key]).convert("RGBA")


def png(im):
    buffer = BytesIO()
    im.save(buffer, format="PNG", compress_level=6)
    return buffer.getvalue()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def size(params, default=(256, 256)):
    w = integer(params.get("width", default[0]), "宽度", 1)
    h = integer(params.get("height", default[1]), "高度", 1)
    if w * h > 16_000_000:
        bad("画布超过1600万像素。")
    return w, h


def validate_sequence(images, durations):
    if not images or len(images) > MAX_FRAMES or sum(im.width * im.height for im in images) > MAX_SEQUENCE_PIXELS:
        bad("序列需要1至240帧，总像素不超过6400万。")
    if len({im.size for im in images}) != 1:
        bad("序列的每帧必须使用同一画布尺寸。")
    if not isinstance(durations, list) or len(durations) != len(images):
        bad("每帧都需要明确的播放时长。")
    for duration in durations:
        integer(duration, "帧时长（ms）", 11, 30000)
    if sum(durations) > 30000:
        bad("单序列总时长最多30000毫秒。")


def frame_delays(weights, target_ms):
    integer(target_ms, "目标总时长", 11, 30000)
    if not weights:
        bad("时序不能为空。")
    total, previous, elapsed, result = sum(Fraction(str(v)) for v in weights), 0, Fraction(0), []
    for weight in weights:
        number(weight, "原时长", 0.001, 30000)
        elapsed += Fraction(str(weight)) * target_ms / total
        boundary = round(elapsed)
        delay = boundary - previous
        if delay < 11:
            bad("目标时长不足，每帧在浏览器中至少需要11毫秒。")
        result.append(delay)
        previous = boundary
    return result


def events(value, durations):
    if not isinstance(value, list) or len(value) > 100:
        bad("事件需要最多100项的列表。")
    result = []
    for event in value:
        fields(event, ("name", "frame", "payload"), ("name", "frame"))
        frame = integer(event["frame"], "事件帧", 0, len(durations) - 1)
        result.append({"name": text(event["name"], "事件名", 64), "frame": frame,
                       "time_ms": sum(durations[:frame]), "payload": event.get("payload")})
    return result


def sequence_files(images, durations, *, loop=True, anchor=None, event_list=None, prefix=""):
    validate_sequence(images, durations)
    if type(loop) is not bool:
        bad("循环设置必须是布尔值。")
    if anchor is None:
        anchor = [images[0].width / 2, images[0].height]
    if not isinstance(anchor, list) or len(anchor) != 2:
        bad("锚点需要[x,y]。")
    anchor = [number(v, "锚点") for v in anchor]
    names = [f"{prefix}frames/{i:04d}.png" for i in range(len(images))]
    files = {name: png(im) for name, im in zip(names, images)}
    preview = prefix + "preview.png"
    buffer = BytesIO()
    images[0].save(buffer, format="PNG", save_all=True, append_images=images[1:], duration=durations,
                   loop=0 if loop else 1, disposal=0, blend=0, compress_level=6)
    files[preview] = buffer.getvalue()
    manifest = {"kind": "sequence", "width": images[0].width, "height": images[0].height,
                "playback": "loop" if loop else "single", "duration_ms": sum(durations),
                "anchor": anchor, "events": events(event_list or [], durations),
                "frames": [{"file": name, "duration_ms": duration, "sha256": fingerprint(files[name])}
                           for name, duration in zip(names, durations)],
                "preview_file": preview, "primary_file": names[0]}
    return files, manifest


def finish(method, inputs, params, files, metadata):
    for name, data in inputs.items():
        portable(name)
        if not isinstance(data, bytes):
            bad("工序输入必须为文件字节。")
    files = dict(files)
    primary = metadata.get("primary_file", "result.png")
    if primary not in files:
        bad("工序没有产生可核对的主图。", "pipeline_output_incomplete")
    files["primary.png"] = files[primary]
    source_files=[]
    for name,data in inputs.items():
        # A role may be both a leaf ("source") and the prefix of other
        # logical input keys ("source/frame.png"). Each gets its own stable
        # directory to avoid a file/directory ambiguity on Windows or in ZIP.
        suffix = PurePosixPath(name).suffix
        if not re.fullmatch(r"\.[A-Za-z0-9_-]{1,12}",suffix):
            if data.startswith(b"\x89PNG\r\n\x1a\n"):suffix=".png"
            elif data[4:8]==b"ftyp":suffix=".mp4"
            elif data[:4]==b"\x1aE\xdf\xa3":suffix=".webm"
            else:suffix=".bin"
        path="source/"+fingerprint(name.encode("utf-8"))+"/content"+suffix.lower()
        files[path]=data
        source_files.append({"key":name,"file":path,"sha256":fingerprint(data)})
    recipe = {"schema_version": 1, "method": method, "params": params,
              "inputs": source_files}
    files["recipe.json"] = json_bytes(recipe)
    metadata = {"schema_version": 1, "method": method, **metadata,
                "media_kind": metadata.get("kind", "image"), "primary_file": "primary.png",
                "source_recipe": "recipe.json", "source_files": [item["file"] for item in source_files]}
    files["manifest.json"] = json_bytes(metadata)
    for name in files:
        portable(name)
    return PipelineResult(files, metadata)
