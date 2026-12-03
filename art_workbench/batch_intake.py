"""Batch import with explicit file order, grouping and candidate lineage."""
from io import BytesIO
import json
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from .errors import WorkbenchError
from .importing import MAX_BYTES, media_files
from .media import open_png
from .pipeline_media import execute
from .project_art import category, character_for
from .service import label, project_for, public_version, version_for
from .workspace import event, new_id, serialize, sha, timestamp


def tags_value(tags):
    if not isinstance(tags, list) or len(tags) > 40:
        raise WorkbenchError(422, "invalid_tags", "作品标签最多 40 个。")
    return list(dict.fromkeys(label(value, "标签", 40) for value in tags))


def put_classification(db, asset, kind, character, tags, expected=None):
    before = db.execute("SELECT rev,tags,trashed_at FROM asset_metadata WHERE asset_id=?", (asset,)).fetchone()
    revision, trashed = (before["rev"], before["trashed_at"]) if before else (0, None)
    if trashed:
        raise WorkbenchError(409, "asset_trashed", "请先从回收站恢复该作品。")
    if expected is not None and (type(expected) is not int or expected != revision):
        raise WorkbenchError(409, "asset_changed", "作品信息已有更新。请重新读取再批量修改。")
    db.execute("INSERT OR REPLACE INTO asset_classifications VALUES(?,?,?)", (asset, kind, character))
    saved_tags = serialize(tags) if tags is not None else before["tags"] if before else "[]"
    db.execute("INSERT OR REPLACE INTO asset_metadata VALUES(?,?,?,NULL)", (asset, revision + 1, saved_tags))


def classify_batch(service, project, key, body):
    selections = body.get("assets")
    if not isinstance(selections, list) or not 1 <= len(selections) <= 128 or any(
        not isinstance(item, dict) or not isinstance(item.get("id"), str) or type(item.get("expected_rev")) is not int
        for item in selections
    ) or len({item["id"] for item in selections}) != len(selections):
        raise WorkbenchError(422, "invalid_asset_selection", "请选择最多 128 件作品及当前元数据修订。")
    kind = category(body["category"]) if "category" in body else None
    tags = tags_value(body["tags"]) if "tags" in body else None
    if kind is None and tags is None and "character_id" not in body:
        raise WorkbenchError(422, "classification_empty", "请选择要修改的类别、角色或标签。")

    def apply(db):
        project_for(db, project)
        character = character_for(db, project, body.get("character_id"))
        for item in selections:
            if not db.execute("SELECT 1 FROM assets WHERE id=? AND project_id=?", (item["id"], project)).fetchone():
                raise WorkbenchError(404, "asset_not_found", "选中的作品不在当前项目中。")
            current = db.execute("SELECT category,character_id FROM asset_classifications WHERE asset_id=?", (item["id"],)).fetchone()
            saved_kind = kind or (current["category"] if current else "uncategorized")
            saved_character = character if "character_id" in body else current["character_id"] if current else None
            put_classification(db, item["id"], saved_kind, saved_character, tags, item["expected_rev"])
            event(db, project, "asset.classified", item["id"])
        return {"updated": [item["id"] for item in selections]}
    return service.workspace.command(f"{project}.classify-batch", key, body, apply)


def source_path(value):
    if not isinstance(value, str) or not value or len(value) > 460 or "\\" in value or ":" in value or "\x00" in value:
        raise WorkbenchError(422, "invalid_source_path", "原文件的相对目录格式无效。")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise WorkbenchError(422, "invalid_source_path", "原文件需要使用来源相对目录。")
    return value


def read_upload(data):
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            names = {item.filename for item in entries}
            if (len(entries) > 129 or len(entries) != len(names) or "batch.json" not in names
                    or sum(item.file_size for item in entries) > MAX_BYTES or archive.getinfo("batch.json").file_size > 128 * 1024):
                raise WorkbenchError(422, "invalid_batch_package", "一次导入最多 128 个文件，总计 128 MiB。")
            groups = json.loads(archive.read("batch.json"))["groups"]
            if not isinstance(groups, list) or not 1 <= len(groups) <= 128:
                raise ValueError()
            sources = {}
            for group in groups:
                if not isinstance(group, dict) or not isinstance(group.get("files"), list) or not group["files"]:
                    raise ValueError()
                for item in group["files"]:
                    key = item["key"]
                    if not isinstance(key, str) or not key.isascii() or not key.isdecimal() or not 1 <= len(key) <= 3:
                        raise ValueError()
                    path = source_path(item["path"])
                    entry = "input/" + key
                    if entry in sources or entry not in names:
                        raise ValueError()
                    sources[entry] = (path, archive.read(entry))
            if set(sources) != names - {"batch.json"}:
                raise ValueError()
            return groups, sources
    except (BadZipFile, KeyError, ValueError, TypeError, OSError, RuntimeError) as exc:
        raise WorkbenchError(422, "invalid_batch_package", "导入批次损坏，或帧序中的源文件有遗漏。") from exc


def prepare_group(group, sources, default_fps):
    inputs = [sources["input/" + item["key"]] for item in group["files"]]
    title = label(group.get("title") or PurePosixPath(inputs[0][0]).name, "作品名称")
    mode = group.get("mode", "image")
    if mode not in ("image", "sequence") or (mode == "image" and len(inputs) != 1) or (mode == "sequence" and len(inputs) < 2):
        raise WorkbenchError(422, "invalid_import_group", "单件图片选一个文件，序列作品至少选两帧。")
    frames = {}
    for index, (path, raw) in enumerate(inputs):
        if path.lower().endswith(".png"):
            with open_png(raw):
                pass
            files, metadata = {"primary.png": raw}, {"media_kind": "image", "primary_file": "primary.png"}
        else:
            files, metadata = media_files(PurePosixPath(path).name, raw)
        frames[f"f{index:03}"] = files["primary.png"]
    if mode == "sequence":
        fps = group.get("fps") or default_fps
        if type(fps) is not int or not 1 <= fps <= 60 or any(
            PurePosixPath(path).suffix.lower() not in (".png", ".jpeg", ".jpg", ".webp") for path, _ in inputs
        ):
            raise WorkbenchError(422, "invalid_sequence_input", "序列需使用静态图片，帧率为 1 到 60。")
        ordered = list(frames)
        durations = [round((i + 1) * 1000 / fps) - round(i * 1000 / fps) for i in range(len(ordered))]
        sequence = execute("sequence.edit@1", frames, {"frames": ordered, "durations_ms": durations})
        files, metadata = sequence.files, sequence.metadata
        for index, (path, raw) in enumerate(inputs):
            files[f"original/{index:03}{PurePosixPath(path).suffix.lower()}"] = raw
    with open_png(files["primary.png"]) as image:
        width, height = image.size
    return {"title": title, "files": files, "metadata": metadata, "paths": [path for path, _ in inputs],
            "kind": category(group.get("category", "animation" if mode == "sequence" else "uncategorized")), "character": group.get("character_id"),
            "tags": tags_value(group["tags"]) if "tags" in group else None, "asset": group.get("asset_id"),
            "size": (width, height)}


def import_batch(service, project, key, data):
    workspace = service.workspace
    scope = f"{project}.batch-import"
    request = {"sha256": sha(data)}
    with workspace.transaction() as db:
        project_for(db, project)
        _, previous = workspace.previous_command(db, scope, key, request)
        if previous is not None:
            return previous
        settings = db.execute("SELECT fps FROM project_art_settings WHERE project_id=?", (project,)).fetchone()
    groups, sources = read_upload(data)
    prepared = [prepare_group(group, sources, settings[0] if settings else 12) for group in groups]
    with workspace.media_guard:
        for item in prepared:
            item["blobs"] = {name: workspace.put_blob(raw) for name, raw in item["files"].items()}

        def apply(db):
            project_for(db, project)
            batch, now = new_id("batch"), timestamp()
            db.execute("INSERT INTO import_batches VALUES(?,?,?)", (batch, project, now))
            items = []
            for item in prepared:
                asset, version = item["asset"], new_id("version")
                parent = None
                if asset:
                    current = db.execute("""SELECT v.id FROM versions v JOIN assets a ON a.id=v.asset_id
                          WHERE a.id=? AND a.project_id=? ORDER BY v.created_at DESC,v.rowid DESC LIMIT 1""", (asset, project)).fetchone()
                    if not current:
                        raise WorkbenchError(404, "asset_not_found", "候选须归入当前项目已有的作品。")
                    parent = current["id"]
                else:
                    asset = new_id("asset")
                    db.execute("INSERT INTO assets VALUES (?,?,?,?)", (asset, project, item["title"], now))
                db.execute("INSERT INTO versions VALUES (?,?,?,NULL,?,?,?,?,?)", (version, asset, parent, *item["size"],
                           item["blobs"]["primary.png"], len(item["files"]["primary.png"]), now))
                metadata = item["metadata"]
                db.execute("INSERT INTO version_metadata VALUES (?,?,?,?)", (version,
                           metadata.get("kind", metadata.get("media_kind", "image")), serialize(metadata), serialize(item["blobs"])))
                if not parent or item["kind"] != "uncategorized" or item["character"] or item["tags"] is not None:
                    put_classification(db, asset, item["kind"], character_for(db, project, item["character"]), item["tags"])
                db.execute("INSERT INTO import_batch_items VALUES(?,?,?,?)", (batch, asset, version, serialize(item["paths"])))
                event(db, project, "asset.imported", asset, version_id=version, batch_id=batch)
                items.append({"asset_id": asset, "version": public_version(version_for(db, version)), "paths": item["paths"]})
            return {"id": batch, "items": items}
        return workspace.command(scope, key, request, apply)
