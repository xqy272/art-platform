"""Read-only legacy art catalog and explicit, idempotent material handover."""
from __future__ import annotations

from contextlib import contextmanager
import json
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3

from .errors import WorkbenchError
from .lifecycle import Lifecycle, _tables
from .media import open_png
from .workspace import event, new_id, serialize, sha, timestamp

SCHEMA = """
CREATE TABLE IF NOT EXISTS lifecycle_legacy_scopes(
    source_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
    project_id TEXT NOT NULL REFERENCES projects(id), title TEXT NOT NULL,
    PRIMARY KEY(source_id,conversation_id)
);
CREATE TABLE IF NOT EXISTS lifecycle_legacy_records(
    source_id TEXT NOT NULL, conversation_id TEXT NOT NULL, kind TEXT NOT NULL,
    record_id TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(source_id,conversation_id,kind,record_id)
);
CREATE TABLE IF NOT EXISTS lifecycle_legacy_files(
    source_id TEXT NOT NULL, conversation_id TEXT NOT NULL, kind TEXT NOT NULL,
    record_id TEXT NOT NULL, name TEXT NOT NULL, blob TEXT NOT NULL,
    asset_id TEXT REFERENCES assets(id), version_id TEXT REFERENCES versions(id),
    PRIMARY KEY(source_id,conversation_id,kind,record_id,name)
);
"""
SECRET_NAMES = {"authorization", "api_key", "openai_api_key", "access_token", "refresh_token",
                "password", "secret", "secret_key", "api-key", "x-api-key"}
ACTIVE = {"queued", "running", "waiting", "clarifying", "validating", "cancelling", "submitting",
          "interrupted", "acceptance_unknown"}


def scrub(value):
    """Keep task identity but never migrate credential values embedded in receipts."""
    if isinstance(value, dict):
        return {key: ("[not migrated]" if key.lower() in SECRET_NAMES else scrub(item))
                for key, item in value.items()}
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if isinstance(value, str) and value[:1] in ("{", "["):
        try:
            return serialize(scrub(json.loads(value)))
        except (ValueError, RecursionError):
            pass
    return value


def _parse(value, default):
    if not isinstance(value, str):
        return default
    try:
        result = json.loads(value)
        return result if isinstance(result, type(default)) else default
    except (ValueError, RecursionError):
        return default


def _record_id(row, index):
    if row.get("id") is not None:
        return str(row["id"])
    parts = [str(row[name]) for name in ("task_id", "name", "version", "rev") if row.get(name) is not None]
    return ":".join(parts) if parts else f"row-{index}"


class LegacyImporter:
    def __init__(self, service, root):
        self.service = service
        self.workspace = service.workspace
        self.lifecycle = Lifecycle(service)
        root = Path(root).expanduser().resolve()
        if root.is_file() and root.name == "studio.sqlite3":
            root = root.parent
        elif not (root / "studio.sqlite3").is_file() and (root / "data" / "studio.sqlite3").is_file():
            root = root / "data"
        self.root = root
        self.database = root / "studio.sqlite3"
        if not self.database.is_file() or not self.database.resolve().is_relative_to(root):
            raise WorkbenchError(404, "legacy_database_missing", "此位置没有旧美术工作台数据库。")
        if root == self.workspace.root:
            raise WorkbenchError(409, "legacy_is_current", "不能把当前新版工作区当作旧数据目录。")
        self.source_id = sha(os.path.normcase(str(root)).encode("utf-8"))
        with self.workspace.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def read(self):
        try:
            db = sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True, timeout=5)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            if "art_conversations" not in _tables(db):
                raise WorkbenchError(409, "legacy_schema_unavailable", "此旧库没有美术会话表，不能推断其归属。")
            try:
                yield db
            finally:
                db.rollback()
        except sqlite3.DatabaseError as exc:
            raise WorkbenchError(409, "legacy_database_invalid", "旧数据库损坏或版本无法读取。旧文件未改动。") from exc
        finally:
            if "db" in locals():
                db.close()

    def path(self, raw, base=None):
        if not isinstance(raw, str) or not raw:
            raise WorkbenchError(422, "legacy_missing_path", "旧记录没有可用的文件路径。")
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = (base or self.root) / path
        path = path.resolve()
        if not path.is_relative_to(self.root):
            raise WorkbenchError(409, "legacy_path_outside", "旧记录引用了所选目录外的文件，请先整理原项目。")
        if not path.is_file():
            raise WorkbenchError(404, "legacy_file_missing", "旧资料缺少原文件。")
        return path

    def _read_file(self, raw, expected=None, base=None):
        file = self.path(raw, base)
        if file.stat().st_size > 512 * 1024 * 1024:
            raise WorkbenchError(413, "legacy_file_too_large", "旧文件超过单次接管大小限制。")
        data = file.read_bytes()
        if expected and sha(data) != expected:
            raise WorkbenchError(409, "legacy_file_changed", "旧文件与记录指纹不一致。", file=file.name)
        return data, file

    @staticmethod
    def _rows(db, table, where="", args=()):
        if table not in _tables(db):
            return []
        return [dict(row) for row in db.execute(f'SELECT * FROM "{table}" ' + where, args)]

    def preview(self):
        with self.read() as db:
            conversations = self._rows(db, "art_conversations", "ORDER BY created,id")
            output = []
            for conv in conversations:
                cid = conv["id"]
                uploads = self._rows(db, "art_uploads", "WHERE conversation_id=? ORDER BY created,id", (cid,))
                tasks = self._rows(db, "tasks", "WHERE project_id=? ORDER BY created,id", (conv["project_id"],))
                task_ids = {row["id"] for row in tasks}
                artifacts = [r for r in self._rows(db, "artifacts") if r.get("task_id") in task_ids]
                files = []
                for upload in uploads:
                    missing = None
                    try:
                        file = self.path(upload.get("file"))
                        if upload.get("sha256"):
                            with file.open("rb") as stream:
                                if hashlib.file_digest(stream, "sha256").hexdigest() != upload["sha256"]:
                                    missing = "legacy_file_changed"
                    except WorkbenchError as exc:
                        missing = exc.code
                    files.append({"id": upload["id"], "name": upload.get("name"), "kind": upload.get("kind"),
                                  "bytes": upload.get("bytes"), "issue": missing})
                output.append({"id": cid, "title": conv.get("title"), "legacy_project_id": conv.get("project_id"),
                               "uploads": files, "artifacts": [{"id": a["id"], "kind": a.get("kind"),
                                                              "usable": bool(a.get("usable"))} for a in artifacts],
                               "tasks": [{"id": t["id"], "state": t.get("status"),
                                          "needs_reconciliation": t.get("status") in ACTIVE} for t in tasks]})
        with self.workspace.transaction() as local:
            imported = {r["conversation_id"]: r["project_id"] for r in local.execute(
                "SELECT conversation_id,project_id FROM lifecycle_legacy_scopes WHERE source_id=?", (self.source_id,))}
        for item in output:
            item["imported_project_id"] = imported.get(item["id"])
        return {"source_id": self.source_id, "conversations": output, "read_only": True,
                "automatic_dispatch": False, "selection_required": True}

    def _collect(self, db, conv, selected_uploads, selected_artifacts):
        cid = conv["id"]
        tasks = self._rows(db, "tasks", "WHERE project_id=? ORDER BY created,id", (conv["project_id"],))
        task_ids = {t["id"] for t in tasks}
        uploads = self._rows(db, "art_uploads", "WHERE conversation_id=? ORDER BY created,id", (cid,))
        artifacts = [r for r in self._rows(db, "artifacts") if r.get("task_id") in task_ids]
        records = {"conversation": [conv], "messages": self._rows(
            db, "art_messages", "WHERE conversation_id=? ORDER BY rowid", (cid,)), "tasks": tasks}
        for table in ("art_executions", "art_results"):
            records[table] = self._rows(db, table, "WHERE conversation_id=?", (cid,))
        for table in ("steps", "asset_jobs", "async_work", "task_contracts", "contract_history",
                      "task_production_profiles", "art_attempts", "art_gaps"):
            records[table] = [row for row in self._rows(db, table) if row.get("task_id") in task_ids]
        result_ids = {r["id"] for r in records.get("art_results", [])}
        records["art_reviews"] = [r for r in self._rows(db, "art_reviews") if r.get("result_id") in result_ids]
        # Metadata belongs to the original private scope; only explicitly selected
        # files become accessible assets. A reference in a message is not a grant.
        records["uploads"] = uploads
        records["artifacts"] = artifacts
        files = []
        issues = []
        for row in uploads:
            if row["id"] not in selected_uploads:
                continue
            try:
                data, path = self._read_file(row.get("file"), row.get("sha256"))
                files.append({"kind": "upload", "record_id": row["id"], "name": path.name,
                              "display_name": row.get("name") or path.name, "data": data})
                # Source bytes (JPEG/WebP) are retained separately from normalized
                # images when present in the same controlled upload directory.
                for original in path.parent.glob("source.*"):
                    if original != path and original.is_file():
                        raw, _ = self._read_file(str(original))
                        files.append({"kind": "upload-source", "record_id": row["id"],
                                      "name": original.name, "display_name": original.name, "data": raw})
            except WorkbenchError as exc:
                issues.append({"kind": "upload", "id": row["id"], "code": exc.code, "message": str(exc)})
        for row in artifacts:
            if row["id"] not in selected_artifacts:
                continue
            try:
                manifest_data, manifest_file = self._read_file(row.get("manifest"), row.get("manifest_hash"))
                content = _parse(manifest_data.decode("utf-8"), {})
                declared = content.get("files")
                if not isinstance(declared, list):
                    raise WorkbenchError(422, "legacy_manifest_files", "旧资产清单没有完整文件列表。")
                folder = self.path(row["manifest"]).parent
                for name in sorted(set([manifest_file.name, *declared])):
                    if not isinstance(name, str) or PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts:
                        raise WorkbenchError(422, "legacy_manifest_path", "旧资产清单中的路径无效。")
                    data, path = self._read_file(name, base=folder)
                    if not path.is_relative_to(folder):
                        raise WorkbenchError(409, "legacy_artifact_outside", "资产引用了本工序目录外的文件。")
                    files.append({"kind": "artifact", "record_id": row["id"], "name": name,
                                  "display_name": f"{row['id']}/{name}", "data": data})
            except (WorkbenchError, UnicodeError, TypeError) as exc:
                issues.append({"kind": "artifact", "id": row["id"], "code": getattr(exc, "code", "legacy_manifest_invalid"),
                               "message": str(exc)})
        for row in records.get("art_results", []):
            # Result archives contain already-published products, not arbitrary
            # unselected private uploads. Preserve the exact original ZIP bytes.
            if row.get("archive"):
                try:
                    data, path = self._read_file(row["archive"], row.get("archive_sha256"))
                    files.append({"kind": "delivery", "record_id": row["id"], "name": path.name,
                                  "display_name": path.name, "data": data})
                except WorkbenchError as exc:
                    issues.append({"kind": "delivery", "id": row["id"], "code": exc.code, "message": str(exc)})
        return records, files, issues

    def import_selected(self, key, conversation_ids, upload_ids=None, artifact_ids=None):
        if (not isinstance(conversation_ids, list) or not conversation_ids
                or any(not isinstance(v, str) for v in conversation_ids)
                or len(conversation_ids) != len(set(conversation_ids))):
            raise WorkbenchError(422, "legacy_selection_required", "请明确选择要接管的旧美术会话。")
        uploads = set(upload_ids or [])
        artifacts = set(artifact_ids or [])
        if any(not isinstance(v, str) for v in uploads | artifacts):
            raise WorkbenchError(422, "legacy_selection_invalid", "旧素材标识无效。")
        collected = []
        with self.read() as db:
            rows = {r["id"]: r for r in self._rows(db, "art_conversations")}
            if set(conversation_ids) - set(rows):
                raise WorkbenchError(404, "legacy_conversation_missing", "选择中有不存在的旧会话。")
            allowed_uploads = {u["id"] for u in self._rows(db, "art_uploads")
                               if u.get("conversation_id") in conversation_ids}
            task_projects = {rows[cid]["project_id"] for cid in conversation_ids}
            task_ids = {r["id"] for r in self._rows(db, "tasks") if r.get("project_id") in task_projects}
            allowed_artifacts = {a["id"] for a in self._rows(db, "artifacts") if a.get("task_id") in task_ids}
            if uploads - allowed_uploads or artifacts - allowed_artifacts:
                raise WorkbenchError(403, "legacy_material_outside_scope", "选择的原件不属于这些旧会话。")
            for cid in conversation_ids:
                records, files, issues = self._collect(db, rows[cid], uploads, artifacts)
                if issues:
                    raise WorkbenchError(409, "legacy_material_incomplete", "所选资料缺失或损坏，请先核对。", issues=issues)
                collected.append((rows[cid], records, files))
        guard = self.lifecycle._media_guard()
        with guard:
            for conv, records, files in collected:
                for item in files:
                    if item["kind"] == "artifact" and item["name"].lower().endswith(".json"):
                        try:
                            document = json.loads(item["data"])
                            if isinstance(document, dict):
                                item["document"] = document
                        except (ValueError, UnicodeError):
                            pass
                for item in files:
                    item["blob"] = self.workspace.put_blob(item.pop("data"))
            def apply(db):
                results = []
                for conv, records, files in collected:
                    cid = conv["id"]
                    prior = db.execute(
                        "SELECT project_id FROM lifecycle_legacy_scopes WHERE source_id=? AND conversation_id=?",
                        (self.source_id, cid),
                    ).fetchone()
                    project_id = prior["project_id"] if prior else new_id("project")
                    if prior is None:
                        title = (conv.get("title") or "旧美术会话")[:80]
                        db.execute("INSERT INTO projects(id,title,created_at) VALUES(?,?,?)",
                                   (project_id, title, timestamp()))
                        db.execute("INSERT INTO lifecycle_legacy_scopes VALUES(?,?,?,?)",
                                   (self.source_id, cid, project_id, title))
                    for kind, rows in records.items():
                        for index, row in enumerate(rows):
                            record_id = _record_id(row, index)
                            db.execute(
                                """INSERT OR IGNORE INTO lifecycle_legacy_records
                                   (source_id,conversation_id,kind,record_id,payload) VALUES(?,?,?,?,?)""",
                                (self.source_id, cid, kind, record_id, serialize(scrub(row))),
                            )
                            state = row.get("status") or row.get("state")
                            if kind in ("tasks", "async_work", "asset_jobs") and state in ACTIVE:
                                db.execute(
                                    "INSERT OR IGNORE INTO lifecycle_reconciliation(kind,entity_id,payload) VALUES(?,?,?)",
                                    (f"legacy.{kind}", self.source_id + ":" + record_id,
                                     serialize({"legacy": scrub(row), "project_id": project_id, "dispatch_owner": "legacy"})),
                                )
                    group_assets = {}
                    for descriptor in [f for f in files if f.get("document", {}).get("kind") == "sequence"]:
                        record_id, old = descriptor["record_id"], descriptor["document"]
                        group = [f for f in files if f["kind"] == "artifact" and f["record_id"] == record_id]
                        available = {f["name"]: f["blob"] for f in group}
                        frames = old.get("frames")
                        if not isinstance(frames, list) or not frames or any(
                            not isinstance(frame, dict) or frame.get("file") not in available or
                            (frame.get("sha256") and frame["sha256"] != available[frame["file"]])
                            for frame in frames
                        ):
                            continue
                        try:
                            timed = []
                            for frame in frames:
                                target = {**frame}
                                milliseconds = frame.get("duration_ms")
                                if milliseconds is None:
                                    milliseconds = max(1, round(float(frame["duration_seconds"]) * 1000))
                                if not isinstance(milliseconds, (int, float)) or not 0 < milliseconds <= 30000:
                                    raise ValueError()
                                target["duration_ms"] = int(milliseconds)
                                timed.append(target)
                            primary = next((entry["file"] for entry in timed if not entry.get("empty")), timed[0]["file"])
                            pixels = self.workspace.read_blob(available[primary])
                            with open_png(pixels) as image:
                                width, height = image.size
                        except (WorkbenchError, KeyError, ValueError, OverflowError):
                            continue
                        prior_asset = db.execute(
                            """SELECT asset_id,version_id FROM lifecycle_legacy_files WHERE
                               source_id=? AND conversation_id=? AND kind='artifact' AND record_id=?
                               AND name=? AND asset_id IS NOT NULL""",
                            (self.source_id, cid, record_id, descriptor["name"]),
                        ).fetchone()
                        if prior_asset:
                            group_assets[record_id] = (prior_asset["asset_id"], prior_asset["version_id"])
                            continue
                        asset_id, version_id = new_id("asset"), new_id("version")
                        created = timestamp()
                        db.execute("INSERT INTO assets VALUES (?,?,?,?)",
                                   (asset_id, project_id, "原动作序列 · " + record_id[-8:], created))
                        db.execute("INSERT INTO versions VALUES (?,?,NULL,NULL,?,?,?,?,?)",
                                   (version_id, asset_id, width, height, available[primary], len(pixels), created))
                        metadata = {**old, "media_kind": "sequence", "primary_file": primary, "frames": timed,
                                    "anchor": (timed[0].get("geometry") or {}).get("output_anchor", old.get("anchor")),
                                    "legacy_artifact_id": record_id, "time_source": "legacy_reported", "verification": "legacy_preserved"}
                        db.execute("INSERT INTO version_metadata VALUES (?,?,?,?)",
                                   (version_id, "sequence", serialize(metadata), serialize(available)))
                        group_assets[record_id] = (asset_id, version_id)
                    for item in files:
                        saved = db.execute(
                            """SELECT asset_id,version_id FROM lifecycle_legacy_files WHERE
                               source_id=? AND conversation_id=? AND kind=? AND record_id=? AND name=?""",
                            (self.source_id, cid, item["kind"], item["record_id"], item["name"]),
                        ).fetchone()
                        if saved:
                            if item["kind"] == "artifact" and item["record_id"] in group_assets and saved["asset_id"] is None:
                                db.execute(
                                    """UPDATE lifecycle_legacy_files SET asset_id=?,version_id=? WHERE source_id=? AND
                                       conversation_id=? AND kind=? AND record_id=? AND name=?""",
                                    (*group_assets[item["record_id"]], self.source_id, cid, item["kind"], item["record_id"], item["name"]),
                                )
                            continue
                        asset_id, version_id = group_assets.get(item["record_id"], (None, None)) if item["kind"] == "artifact" else (None, None)
                        if asset_id is None and item["name"].lower().endswith(".png") and item["kind"] in ("upload", "artifact"):
                            try:
                                raw = self.workspace.read_blob(item["blob"])
                                with open_png(raw) as image:
                                    width, height = image.size
                                asset_id, version_id = new_id("asset"), new_id("version")
                                created = timestamp()
                                db.execute("INSERT INTO assets(id,project_id,name,created_at) VALUES(?,?,?,?)",
                                           (asset_id, project_id, item["display_name"][:120], created))
                                db.execute(
                                    """INSERT INTO versions(id,asset_id,parent_id,work_id,width,height,blob,bytes,created_at)
                                       VALUES(?,?,NULL,NULL,?,?,?,?,?)""",
                                    (version_id, asset_id, width, height, item["blob"], len(raw), created),
                                )
                            except WorkbenchError:
                                # Unsupported large/APNG sources remain verbatim
                                # downloadable legacy files, never fake PNG assets.
                                asset_id = version_id = None
                        db.execute(
                            """INSERT INTO lifecycle_legacy_files VALUES(?,?,?,?,?,?,?,?)""",
                            (self.source_id, cid, item["kind"], item["record_id"], item["name"],
                             item["blob"], asset_id, version_id),
                        )
                    event(db, project_id, "legacy.imported", project_id, source_id=self.source_id, legacy_conversation_id=cid)
                    results.append({"legacy_conversation_id": cid, "project_id": project_id,
                                    "already_imported": prior is not None})
                return {"source_id": self.source_id, "projects": results, "dispatch_resumed": False}
            return self.workspace.command("legacy.import", key, {
                "source_id": self.source_id, "conversation_ids": sorted(conversation_ids),
                "upload_ids": sorted(uploads), "artifact_ids": sorted(artifacts),
            }, apply)

    def history(self, conversation_id):
        return LegacyArchive(self.service, self.source_id).history(conversation_id)

    def file(self, conversation_id, kind, record_id, name):
        return LegacyArchive(self.service, self.source_id).file(conversation_id, kind, record_id, name)


class LegacyArchive:
    """Read imported legacy bytes after the original drive has been disconnected."""
    def __init__(self, service, source_id):
        if not isinstance(source_id, str) or not re.fullmatch(r"[a-f0-9]{64}", source_id):
            raise WorkbenchError(422, "legacy_source_invalid", "旧档案来源标识无效。")
        self.service, self.workspace, self.source_id = service, service.workspace, source_id
        Lifecycle(service)

    @staticmethod
    def scopes(service, project_id=None):
        Lifecycle(service)
        with service.workspace.transaction() as db:
            rows = (db.execute("SELECT * FROM lifecycle_legacy_scopes WHERE project_id=?", (project_id,))
                    if project_id else db.execute("SELECT * FROM lifecycle_legacy_scopes"))
            return [dict(row) for row in rows]

    def history(self, conversation_id):
        with self.workspace.transaction() as db:
            scope = db.execute("SELECT * FROM lifecycle_legacy_scopes WHERE source_id=? AND conversation_id=?",
                               (self.source_id, conversation_id)).fetchone()
            if scope is None:
                raise WorkbenchError(404, "legacy_scope_not_imported", "该旧会话尚未接管。")
            records = [dict(row) | {"payload": json.loads(row["payload"])} for row in db.execute(
                "SELECT * FROM lifecycle_legacy_records WHERE source_id=? AND conversation_id=? ORDER BY kind,record_id",
                (self.source_id, conversation_id))]
            files = [dict(row) for row in db.execute(
                "SELECT * FROM lifecycle_legacy_files WHERE source_id=? AND conversation_id=? ORDER BY kind,record_id,name",
                (self.source_id, conversation_id))]
        return {"scope": dict(scope), "records": records, "files": files, "read_only": True}

    def file(self, conversation_id, kind, record_id, name):
        with self.workspace.transaction() as db:
            row = db.execute(
                """SELECT blob FROM lifecycle_legacy_files WHERE source_id=? AND conversation_id=?
                   AND kind=? AND record_id=? AND name=?""", (self.source_id, conversation_id, kind, record_id, name),
            ).fetchone()
            if row is None:
                raise WorkbenchError(404, "legacy_file_not_granted", "此原件未在该旧会话范围接管。")
        return self.workspace.read_blob(row["blob"])
