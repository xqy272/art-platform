"""Real media intake. Original bytes remain alongside the decoded preview."""
from io import BytesIO
import json
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageOps, UnidentifiedImageError

from .errors import WorkbenchError
from .media import open_png
from .service import label, project_for, public_version, version_for
from .workspace import event, new_id, serialize, sha, timestamp

MAX_BYTES = 128 * 1024 * 1024


def media_files(name, data):
    extension = PurePosixPath(name).suffix.lower()
    if extension == ".mp4":
        from .pipeline_media import execute
        result = execute("video.extract@1", {"source": data}, {"fps": 8, "duration_ms": 2000})
        return result.files, result.metadata
    if extension == ".zip":
        try:
            with ZipFile(BytesIO(data)) as archive:
                infos = archive.infolist()
                if (len(infos) > 512 or sum(f.file_size for f in infos) > 256 * 1024 * 1024
                        or len({i.filename for i in infos}) != len(infos)):
                    raise WorkbenchError(413, "media_bundle_too_large", "媒体包大小或文件数超出当前导入范围。")
                files = {}
                for item in infos:
                    if item.is_dir():
                        continue
                    path = PurePosixPath(item.filename)
                    if path.is_absolute() or ".." in path.parts or "\\" in item.filename or ":" in item.filename:
                        raise WorkbenchError(422, "unsafe_media_path", "媒体包中的路径无效。")
                    files[item.filename] = archive.read(item)
                metadata = {}
                if "manifest.json" in files:
                    try:
                        candidate = json.loads(files["manifest.json"])
                        if isinstance(candidate, dict):
                            metadata = candidate
                    except (ValueError, UnicodeError):
                        raise WorkbenchError(422, "invalid_media_manifest", "媒体包清单无法读取。") from None
                primary = metadata.get("primary_file", metadata.get("primary", "primary.png"))
                if not isinstance(primary, str) or primary not in files:
                    primary = next((n for n in files if n.lower().endswith(".png")), None)
                if not primary:
                    raise WorkbenchError(422, "media_preview_missing", "媒体包需要一个实际 PNG 预览或源帧。")
                with open_png(files[primary]):
                    pass
                files["primary.png"] = files[primary]
                metadata.update(primary_file="primary.png")
                metadata.setdefault("media_kind", metadata.get("kind", "source_bundle"))
                files["source/original.zip"] = data
                return files, metadata
        except (BadZipFile, OSError, RuntimeError):
            raise WorkbenchError(422, "invalid_media_zip", "媒体 ZIP 无法读取，原项目未更改。") from None
    try:
        if len(data) > 24 * 1024 * 1024:
            raise WorkbenchError(413, "image_too_large", "静态图片不应超过 24 MiB。")
        with Image.open(BytesIO(data), formats=["JPEG", "WEBP"]) as image, BytesIO() as output:
            if image.width * image.height > 24_000_000 or getattr(image, "n_frames", 1) != 1:
                raise WorkbenchError(415, "unsupported_image", "此入口只接收 2400 万像素以内的静态图片。")
            image.load()
            ImageOps.exif_transpose(image).convert("RGBA").save(output, format="PNG")
            rendered = output.getvalue()
        return {"primary.png": rendered, "source/original" + extension: data}, {
            "media_kind": "image", "primary_file": "primary.png", "source_name": name,
            "orientation": "exif_applied_to_preview", "original_sha256": sha(data),
        }
    except (UnidentifiedImageError, OSError, ValueError):
        raise WorkbenchError(415, "unsupported_media", "暂无法读取这种媒体。支持静态 PNG/JPEG/WebP、MP4 和带 PNG 预览的源 ZIP。") from None


def import_media(service, project, key, name, data):
    name = label(name, "文件名")
    if name.lower().endswith(".png"):
        return service.import_png(project, key, name, data)
    if len(data) > MAX_BYTES:
        raise WorkbenchError(413, "media_too_large", "媒体文件超过 128 MiB。")
    ws = service.workspace
    payload = {"name": name, "sha256": sha(data)}
    scope = f"{project}.media.import"
    with ws.transaction() as db:
        project_for(db, project)
        _, previous = ws.previous_command(db, scope, key, payload)
        if previous:
            return previous
    files, metadata = media_files(name, data)
    primary = files["primary.png"]
    with open_png(primary) as image:
        width, height = image.size
    with ws.media_guard:
        blobs = {name: ws.put_blob(content) for name, content in files.items()}
        def apply(db):
            asset, version, now = new_id("asset"), new_id("version"), timestamp()
            db.execute("INSERT INTO assets VALUES (?,?,?,?)", (asset, project, name, now))
            db.execute("INSERT INTO versions VALUES (?,?,NULL,NULL,?,?,?,?,?)",
                       (version, asset, width, height, blobs["primary.png"], len(primary), now))
            db.execute("INSERT INTO version_metadata VALUES (?,?,?,?)",
                       (version, metadata.get("media_kind", "image"), serialize(metadata), serialize(blobs)))
            event(db, project, "asset.imported", asset, version_id=version, media_kind=metadata.get("media_kind"))
            return {"asset_id": asset, "version": public_version(version_for(db, version)), "same_content_asset_id": None}
        return ws.command(scope, key, payload, apply)
