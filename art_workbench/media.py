"""Deterministic PNG import and crop; originals are kept byte for byte."""
from __future__ import annotations

from io import BytesIO
from PIL import Image, UnidentifiedImageError

from .errors import WorkbenchError

MAX_IMAGE_BYTES = 24 * 1024 * 1024
MAX_PIXELS = 24_000_000
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
CROP_METHOD = "local.crop@1"


def open_png(data: bytes) -> Image.Image:
    if len(data) > MAX_IMAGE_BYTES:
        raise WorkbenchError(413, "image_too_large", "原图超过 24 MiB。请先缩小文件。")
    if not data.startswith(PNG_SIGNATURE):
        raise WorkbenchError(415, "unsupported_media", "当前工作台接受静态 PNG。")
    try:
        with Image.open(BytesIO(data), formats=["PNG"]) as im:
            if im.width * im.height > MAX_PIXELS:
                raise WorkbenchError(413, "image_too_large", "原图像素数超过 2400 万。")
            if getattr(im, "n_frames", 1) != 1 or getattr(im, "is_animated", False):
                raise WorkbenchError(415, "unsupported_media", "动图请先保留原件，当前入口只接收静态 PNG。")
            im.verify()
        with Image.open(BytesIO(data), formats=["PNG"]) as im:
            im.load()
            return im.copy()
    except Image.DecompressionBombError as exc:
        raise WorkbenchError(413, "image_too_large", "原图像素数超过 2400 万。") from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise WorkbenchError(422, "invalid_png", "PNG 无法完整解码。请检查原文件。") from exc


def crop_rect(value, width: int, height: int) -> dict:
    fields = ("x", "y", "width", "height")
    if not isinstance(value, dict) or set(value) != set(fields) or any(type(value[k]) is not int for k in fields):
        raise WorkbenchError(422, "invalid_crop", "裁切范围需要整数像素坐标和宽高。")
    x, y, w, h = (value[k] for k in fields)
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
        raise WorkbenchError(422, "invalid_crop", "裁切范围必须在原图内，且宽高大于零。")
    return {k: value[k] for k in fields}


def crop_png(data: bytes, rect: dict) -> bytes:
    with open_png(data) as image:
        r = crop_rect(rect, *image.size)
        x, y = r["x"], r["y"]
        with image.crop((x, y, x + r["width"], y + r["height"])) as cropped, BytesIO() as output:
            # Crop copies pixels without resampling, including palette and alpha.
            # Drop EXIF orientation: the crop uses the declared PNG pixel grid.
            cropped.info.pop("exif", None)
            cropped.save(output, format="PNG", compress_level=6)
            return output.getvalue()
