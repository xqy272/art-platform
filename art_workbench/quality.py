"""Technical observations are evidence, not artistic approval."""
from io import BytesIO
from PIL import Image


def image_report(data):
    with Image.open(BytesIO(data)) as image:
        image.load()
        rgba = image.convert("RGBA")
        alpha = rgba.getchannel("A")
        colors = rgba.getcolors(maxcolors=257)
        bounds = alpha.getbbox()
        return {
            "decoded": True, "size": list(image.size), "mode": image.mode,
            "alpha_range": list(alpha.getextrema()), "visible_bounds": list(bounds) if bounds else None,
            "color_count": len(colors) if colors else ">257",
            "empty": bounds is None, "artistic_review": "pending",
        }


def version_report(files, metadata, primary):
    image = image_report(files[primary])
    warnings = []
    if image["empty"]:
        warnings.append("预览没有可见像素。")
    frames = metadata.get("frames", [])
    if isinstance(frames, list) and frames:
        hashes = [f.get("sha256") for f in frames]
        duration = sum(f.get("duration_ms", 0) for f in frames if isinstance(f.get("duration_ms"), (int, float)))
        sequence = {"frames": len(frames), "duration_ms": duration,
                    "unique_frame_hashes": len({h for h in hashes if h}), "anchor": metadata.get("anchor"),
                    "events": metadata.get("events", [])}
        if hashes and len({h for h in hashes if h}) == 1:
            warnings.append("所有帧内容相同；请按实际用途检查是否预期静止。")
        if metadata.get("loop") or metadata.get("playback") == "loop":
            warnings.append("循环首尾与动作表现仍需播放审阅，不能由帧数证明通过。")
    else:
        sequence = None
    return {"image": image, "sequence": sequence, "warnings": warnings, "artistic_review": "pending"}
