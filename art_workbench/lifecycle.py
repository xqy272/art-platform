"""Portable projects, consistent workspace backup, and guarded local maintenance.

This module never opens a restored work queue.  Recovery is a separate user
decision; portable packages don't contain credentials or dispatch authority.
"""
from __future__ import annotations

from contextlib import closing, nullcontext
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import tempfile
import time
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from .errors import WorkbenchError
from .media import open_png
from .workspace import APPLICATION_ID, DB_NAME, SCHEMA_VERSION, Workspace, event, new_id, serialize, sha, timestamp

PACKAGE_SCHEMA = 1
MAX_PACKAGE_BYTES = 1024 * 1024 * 1024
MAX_PACKAGE_FILES = 20_000
HASH = re.compile(r"[a-f0-9]{64}")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
PENDING_STATES = {"queued", "running", "claimed", "submitting", "acceptance_unknown", "interrupted", "waiting",
                  "received", "streaming", "polling", "unknown", "accepted", "waiting_approval", "prepared",
                  "waiting_work", "waiting_decision", "needs_decision", "authorized", "reviewing", "pending"}
# IDs in the platform's tool arguments, not arbitrary strings returned by a model.
CHECKPOINT_IDS = {
    "project_id", "asset_id", "version_id", "base_version_id", "source_version_id",
    "mask_version_id", "candidate_version_id", "work_id", "reference_id",
}
CHECKPOINT_STRUCTURES = {"arguments", "params", "refs", "inputs", "items", "options"}
PORTABLE_TEXT = {"title", "name", "text", "note", "prompt", "description", "caption",
                 "error_message", "provider_id", "request_hash", "client_key", "approved", "receipt"}
CONNECTION_FIELDS = ("kind", "base_url", "model", "protocol")
CONNECTION_OPTIONS = ("max_requests", "reasoning_effort")
SCHEMA = """
CREATE TABLE IF NOT EXISTS lifecycle_projects(
    project_id TEXT PRIMARY KEY REFERENCES projects(id), archived_at TEXT
);
CREATE TABLE IF NOT EXISTS lifecycle_checkouts(
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
    asset_id TEXT NOT NULL REFERENCES assets(id), base_version_id TEXT NOT NULL REFERENCES versions(id),
    adoption_rev INTEGER NOT NULL, source_blob TEXT NOT NULL, package_blob TEXT,
    state TEXT NOT NULL, imported_version_id TEXT REFERENCES versions(id), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lifecycle_packages(
    digest TEXT NOT NULL, project_id TEXT NOT NULL REFERENCES projects(id),
    kind TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(digest,kind)
);
CREATE TABLE IF NOT EXISTS lifecycle_reconciliation(
    kind TEXT NOT NULL, entity_id TEXT NOT NULL, payload TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'needs_review', PRIMARY KEY(kind,entity_id)
);
CREATE TABLE IF NOT EXISTS lifecycle_maintenance(
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lifecycle_trash(
    digest TEXT PRIMARY KEY, trashed_at REAL NOT NULL, expires_at REAL NOT NULL
);
"""


def _tables(db):
    return [r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ) if IDENT.fullmatch(r[0])]


def _columns(db, table):
    if not IDENT.fullmatch(table):
        raise WorkbenchError(422, "invalid_table", "项目包表名无效。")
    return [r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]


def _json(data):
    try:
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError("not an object")
        return value
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise WorkbenchError(422, "invalid_package", "项目清单不是有效的 JSON 对象。") from exc


def _safe_path(value):
    if not isinstance(value, str) or not value or "\\" in value or any(ord(c) < 32 for c in value):
        raise WorkbenchError(422, "invalid_package_path", "包内文件路径无效。")
    p = PurePosixPath(value)
    if p.is_absolute() or str(p) != value or any(part in (".", "..", "") or ":" in part for part in p.parts):
        raise WorkbenchError(422, "invalid_package_path", "包内文件不能离开项目目录。")
    return value


def pack(kind, files: dict[str, bytes], **metadata) -> bytes:
    if len(files) > MAX_PACKAGE_FILES or sum(len(data) for data in files.values()) > MAX_PACKAGE_BYTES:
        raise WorkbenchError(413, "package_too_large", "本次本地包超过 1 GiB 或文件数限制。请先缩小项目范围。")
    entries = []
    for path, data in files.items():
        _safe_path(path)
        if path == "manifest.json":
            raise WorkbenchError(422, "invalid_package_path", "清单路径保留给平台使用。")
        entries.append({"path": path, "sha256": sha(data), "bytes": len(data)})
    manifest = {"schema_version": PACKAGE_SCHEMA, "kind": kind, "files": entries, **metadata}
    with BytesIO() as output:
        with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", (serialize(manifest) + "\n").encode("utf-8"))
            for path, data in files.items():
                archive.writestr(path, data)
        return output.getvalue()


def unpack(data: bytes):
    if not isinstance(data, bytes) or len(data) > MAX_PACKAGE_BYTES:
        raise WorkbenchError(413, "package_too_large", "包超过当前导入大小限制。")
    try:
        with ZipFile(BytesIO(data)) as archive:
            infos = archive.infolist()
            names = [i.filename for i in infos]
            if (len(names) > MAX_PACKAGE_FILES + 1 or len(names) != len(set(names))
                    or sum(i.file_size for i in infos) > MAX_PACKAGE_BYTES
                    or "manifest.json" not in names):
                raise WorkbenchError(422, "invalid_package", "包有重复文件、缺清单或超出解压限制。")
            for info in infos:
                _safe_path(info.filename)
                if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16) or info.flag_bits & 1:
                    raise WorkbenchError(422, "invalid_package", "包不能包含目录项、符号链接或加密文件。")
            info = archive.getinfo("manifest.json")
            if info.file_size > 4 * 1024 * 1024:
                raise WorkbenchError(422, "invalid_package", "包清单过大。")
            manifest = _json(archive.read("manifest.json"))
            if manifest.get("schema_version") != PACKAGE_SCHEMA or not isinstance(manifest.get("files"), list):
                raise WorkbenchError(409, "unsupported_package_schema", "当前版本不支持此包清单。")
            files = {}
            expected = set()
            for entry in manifest["files"]:
                if (not isinstance(entry, dict) or set(entry) != {"path", "bytes", "sha256"}
                        or type(entry["bytes"]) is not int or entry["bytes"] < 0
                        or not isinstance(entry["sha256"], str) or not HASH.fullmatch(entry["sha256"])):
                    raise WorkbenchError(422, "invalid_package", "包文件清单格式无效。")
                name = _safe_path(entry["path"])
                if name == "manifest.json" or name in expected or name not in names:
                    raise WorkbenchError(422, "incomplete_package", "清单中的文件缺失或重复。")
                expected.add(name)
                raw = archive.read(name)
                if len(raw) != entry["bytes"] or sha(raw) != entry["sha256"]:
                    raise WorkbenchError(422, "package_hash_mismatch", "包中有文件校验失败，未执行导入。", file=name)
                files[name] = raw
            if set(names) != expected | {"manifest.json"}:
                raise WorkbenchError(422, "invalid_package", "包有未登记文件。")
            return manifest, files
    except (BadZipFile, KeyError, RuntimeError, OSError, EOFError) as exc:
        raise WorkbenchError(422, "invalid_package", "包不完整、已损坏或无法读取。") from exc


def _digests(value):
    if isinstance(value, str):
        if HASH.fullmatch(value):
            yield value
        elif value[:1] in ("[", "{"):
            try:
                yield from _digests(json.loads(value))
            except (ValueError, RecursionError):
                pass
    elif isinstance(value, dict):
        for item in value.values():
            yield from _digests(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _digests(item)


def _content_digests(value, name=""):
    if name == "blob" or name.endswith("_blob") or name == "files":
        yield from _digests(value)
        return
    if isinstance(value, str) and value[:1] in ("[", "{"):
        try:
            yield from _content_digests(json.loads(value))
        except (ValueError, RecursionError):
            pass
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from _content_digests(child, key)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _content_digests(child)


def _checkpoint_arguments(value, mapping, field="arguments", depth=0):
    if depth > 32:
        raise WorkbenchError(422, "invalid_agent_checkpoint", "项目包的工具参数嵌套过深。")
    if isinstance(value, str):
        if field in CHECKPOINT_IDS:
            return mapping.get(value, value)
        if field in CHECKPOINT_STRUCTURES and value.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(value)
            except (ValueError, RecursionError):
                return value
            remapped = _checkpoint_arguments(parsed, mapping, field, depth + 1)
            return serialize(remapped) if remapped != parsed else value
        return value
    if isinstance(value, list):
        return [_checkpoint_arguments(child, mapping, field, depth + 1) for child in value]
    if isinstance(value, dict):
        return {key: _checkpoint_arguments(child, mapping, key, depth + 1) for key, child in value.items()}
    return value


def _checkpoint_response(raw, mapping):
    """Rewrite only actual tool arguments for replay; keep provider text verbatim."""
    response = _json(raw)
    def items(value):
        return value if isinstance(value, list) else []
    calls = [item for item in items(response.get("output"))
             if isinstance(item, dict) and item.get("type") == "function_call"]
    calls.extend(call for call in items(response.get("tool_calls")) if isinstance(call, dict))
    for choice in items(response.get("choices")):
        message = choice.get("message") if isinstance(choice, dict) else None
        if isinstance(message, dict):
            calls.extend(call["function"] for call in items(message.get("tool_calls"))
                         if isinstance(call, dict) and isinstance(call.get("function"), dict))
    changed = False
    for call in calls:
        if "arguments" in call:
            before = call["arguments"]
            mapped = _checkpoint_arguments(before, mapping)
            if mapped != before:
                call["arguments"] = mapped
                changed = True
    return serialize(response).encode("utf-8") if changed else raw


def _safe_connection_requirements(db, tables):
    """Export frozen connection requirements, not secrets or executable CLI settings."""
    pairs = {(row["connection_id"], row.get("connection_rev")) for rows in tables.values() for row in rows
             if isinstance(row.get("connection_id"), str)}
    results = []
    for identifier, rev in sorted(pairs, key=lambda pair: (pair[0], pair[1] or 0)):
        if not rev:
            continue
        frozen = db.execute("SELECT config FROM connection_versions WHERE connection_id=? AND rev=?",
                            (identifier, rev)).fetchone()
        if not frozen:
            continue
        config = _json(frozen["config"])
        options = config.get("defaults", {})
        results.append({k: config.get(k) for k in ("name", *CONNECTION_FIELDS)} | {
            "id": identifier, "rev": rev, "requires_key": bool(config.get("credential_ref")),
            "options": {k: options[k] for k in CONNECTION_OPTIONS if k in options},
        })
    return results


def _equivalent_chat_connections(workspace, db, requirements):
    if not isinstance(requirements, list) or not requirements:
        return {}
    from .connections import Connections
    connections = Connections(workspace)
    candidates = []
    for row in db.execute(
        """SELECT c.id,c.config_version,v.config FROM connections c
           JOIN connection_versions v ON v.connection_id=c.id AND v.rev=c.config_version
           WHERE c.kind='chat'"""
    ):
        config = _json(row["config"])
        try:
            credentials_present = bool(connections.secret(config))
        except WorkbenchError:
            continue
        candidates.append((row["id"], row["config_version"], config, credentials_present))
    resolved = {}
    for req in requirements:
        if (not isinstance(req, dict) or req.get("kind") != "chat" or not isinstance(req.get("id"), str)
                or type(req.get("rev")) is not int or type(req.get("requires_key")) is not bool
                or not isinstance(req.get("options"), dict)):
            # Old packages and external runners need an explicit local connection
            # selection; never infer it from a default connector.
            continue
        matches = []
        for identifier, rev, config, has_key in candidates:
            options = config.get("defaults", {})
            if (has_key == req["requires_key"] and all(req.get(k) == config.get(k) for k in CONNECTION_FIELDS)
                    and req["options"] == {k: options[k] for k in CONNECTION_OPTIONS if k in options}):
                matches.append((identifier, rev))
        if len(matches) == 1:
            resolved[(req["id"], req["rev"])] = matches[0]
    return resolved


def referenced_blobs(db):
    """Managed content references; request fingerprints are not media files."""
    found = set()
    for table in _tables(db):
        if table in ("manifests", "lifecycle_maintenance", "lifecycle_legacy_records"):
            continue
        cols = _columns(db, table)
        for row in db.execute(f'SELECT * FROM "{table}"'):
            for col, value in zip(cols, row):
                found.update(_content_digests(value, col))
    return found


def _block_pending(db):
    """Restore never authorizes an automatic request or resumes an old worker."""
    tables = set(_tables(db))
    pending = []
    for table in tables:
        if table.startswith("lifecycle_") or table in ("events", "commands"):
            continue
        cols = _columns(db, table)
        state = "state" if "state" in cols else "status" if "status" in cols else None
        if not state or "id" not in cols:
            continue
        for row in db.execute(f'SELECT * FROM "{table}"'):
            row = dict(row)
            if row.get(state) not in PENDING_STATES:
                continue
            pending.append({"kind": table, "entity_id": row["id"], "old_state": row[state]})
            db.execute(
                "INSERT OR REPLACE INTO lifecycle_reconciliation(kind,entity_id,payload) VALUES(?,?,?)",
                (table, row["id"], serialize(row)),
            )
            # Work-order tables may have CHECKs with only queued/running/ready/failed.
            # 'failed' is deliberately non-dispatchable and the old identity lives
            # in reconciliation; this is not a declaration that remote work failed.
            terminal = ("cancelled" if table == "external_requests" and row[state] == "prepared" else
                        "acceptance_unknown" if table == "external_requests" else
                        "interrupted" if table in ("chat_turns", "messages") else "failed")
            changes = {state: terminal}
            if "error_code" in cols:
                changes["error_code"] = "restored_needs_review"
            if "error_message" in cols:
                changes["error_message"] = "从备份恢复；先核对原任务身份，再决定后续处理。"
            assignments = ",".join(f'"{k}"=?' for k in changes)
            try:
                db.execute(f'UPDATE "{table}" SET {assignments} WHERE id=?', (*changes.values(), row["id"]))
                if table == "external_requests" and row[state] == "prepared" and row.get("work_id"):
                    work = db.execute("SELECT project_id FROM work_orders WHERE id=?", (row["work_id"],)).fetchone()
                    if work and "project_limits" in tables:
                        db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-1) WHERE project_id=?",
                                   (work[0],))
            except sqlite3.IntegrityError:
                # Future adapters may use a different terminal set.  Never invent
                # one. Refuse the restore instead of silently leaving it runnable.
                raise WorkbenchError(409, "unsupported_pending_schema",
                                     "该版本的未结任务无法安全恢复为待核对，请先升级程序。", table=table)
    return pending


class Lifecycle:
    def __init__(self, service):
        self.service = service
        self.workspace = service.workspace
        self.ensure()

    def ensure(self):
        with self.workspace.connect() as db:
            db.executescript(SCHEMA)
            # Project packages can include read-only legacy scopes even when the
            # destination has never opened an old studio directory.
            from .legacy import SCHEMA as LEGACY_SCHEMA
            db.executescript(LEGACY_SCHEMA)

    def _media_guard(self):
        return getattr(self.workspace, "media_guard", nullcontext())

    def preview_backup(self):
        with self.workspace.transaction() as db:
            counts = {table: db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in _tables(db)}
            hashes = referenced_blobs(db)
        missing = []
        media_bytes = 0
        for digest in hashes:
            try:
                media_bytes += len(self.workspace.read_blob(digest))
            except WorkbenchError as exc:
                missing.append({"sha256": digest, "reason": exc.code})
        return {"kind": "workspace-backup", "store_epoch": self.workspace.epoch, "counts": counts,
                "files": len(hashes), "media_bytes": media_bytes, "missing": missing,
                "credentials_included": False, "can_backup": not missing}

    def backup(self):
        with self._media_guard(), self.workspace.transaction(write=True):
            # Another connection can perform the official SQLite online backup
            # while this short write lock freezes business references and cleanup.
            with tempfile.TemporaryDirectory() as tmp:
                target = Path(tmp) / DB_NAME
                with self.workspace.connect(read_only=True) as source, closing(sqlite3.connect(target)) as dest, dest:
                    source.backup(dest)
                with closing(sqlite3.connect(target)) as snapshot:
                    snapshot.row_factory = sqlite3.Row
                    if "manifests" in _tables(snapshot):
                        snapshot.execute("DELETE FROM manifests")
                        snapshot.commit()
                    hashes = referenced_blobs(snapshot)
                    counts = {t: snapshot.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in _tables(snapshot)}
                    schema = snapshot.execute("PRAGMA user_version").fetchone()[0]
                files = {DB_NAME: target.read_bytes()}
                for digest in sorted(hashes):
                    raw = self.workspace.read_blob(digest)
                    files[f"blobs/{digest[:2]}/{digest}"] = raw
            return pack("workspace-backup", files, database_schema=schema, store_epoch=self.workspace.epoch,
                        created_at=timestamp(), counts=counts, credentials_included=False,
                        requires_reconciliation=True)

    def preview_package(self, data):
        manifest, files = unpack(data)
        result = {k: manifest.get(k) for k in ("kind", "database_schema", "store_epoch", "project", "created_at", "counts")}
        result.update(files=len(files), bytes=sum(map(len, files.values())), sha256=sha(data),
                      credentials_included=False, missing=[], valid=True)
        if manifest.get("kind") == "workspace-backup":
            self._validate_backup(manifest, files)
        elif manifest.get("kind") == "art-project":
            content = self._validate_project(manifest, files)
            with self.workspace.transaction() as db:
                local = set(_tables(db))
                result["unsupported_tables"] = sorted(set(content["tables"]) - local)
                title = content["project"]["title"]
                result["same_title_projects"] = [dict(row) for row in db.execute(
                    "SELECT id,title FROM projects WHERE title=?", (title,))]
            result["requires_connections"] = content.get("connection_requirements", [])
        elif manifest.get("kind") == "art-checkout":
            self._validate_checkout(manifest, files)
        else:
            raise WorkbenchError(415, "unsupported_package_kind", "该文件不是平台项目包、备份或签出包。")
        return result

    @staticmethod
    def _validate_backup(manifest, files):
        try:
            return Lifecycle._check_backup(manifest, files)
        except sqlite3.DatabaseError as exc:
            raise WorkbenchError(422, "invalid_backup_database", "备份数据库损坏或结构无法读取。") from exc

    @staticmethod
    def _check_backup(manifest, files):
        if manifest.get("kind") != "workspace-backup" or DB_NAME not in files:
            raise WorkbenchError(415, "not_workspace_backup", "请选择完整的工作区备份。")
        schema = manifest.get("database_schema")
        if type(schema) is not int or schema > SCHEMA_VERSION or schema < 1:
            raise WorkbenchError(409, "unsupported_database_schema", "备份数据库版本与当前程序不兼容。")
        for path, raw in files.items():
            if path == DB_NAME:
                continue
            digest = path.rsplit("/", 1)[-1]
            if not HASH.fullmatch(digest) or path != f"blobs/{digest[:2]}/{digest}" or sha(raw) != digest:
                raise WorkbenchError(422, "invalid_backup_layout", "备份受管文件路径或指纹不匹配。")
        with tempfile.TemporaryDirectory() as tmp:
            dbfile = Path(tmp) / DB_NAME
            dbfile.write_bytes(files[DB_NAME])
            with closing(sqlite3.connect(dbfile.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                if (db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                        or db.execute("PRAGMA user_version").fetchone()[0] != schema
                        or db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"):
                    raise WorkbenchError(422, "invalid_backup_database", "备份数据库校验失败。")
                required = {"meta", "projects", "assets", "versions", "work_orders", "adoption", "deliveries"}
                if not required <= set(_tables(db)) or db.execute("PRAGMA foreign_key_check").fetchall():
                    raise WorkbenchError(422, "invalid_backup_relations", "备份的业务对象或引用关系不完整。")
                epoch = db.execute("SELECT value FROM meta WHERE key='epoch'").fetchone()
                if epoch is None or not isinstance(epoch[0], str):
                    raise WorkbenchError(422, "invalid_backup_epoch", "备份没有工作区身份。")
                missing = [h for h in referenced_blobs(db) if f"blobs/{h[:2]}/{h}" not in files]
                if missing:
                    raise WorkbenchError(422, "incomplete_backup", "备份缺少有引用的原件或产物。", digests=missing)

    def restore(self, data, target):
        manifest, files = unpack(data)
        self._validate_backup(manifest, files)
        target = Path(target).expanduser().resolve()
        if target == self.workspace.root or (target.exists() and (not target.is_dir() or any(target.iterdir()))):
            raise WorkbenchError(409, "restore_target_not_empty", "恢复目标必须是另一个新的空目录。")
        if target.is_relative_to(self.workspace.root):
            raise WorkbenchError(409, "restore_inside_workspace", "恢复目录不能位于当前工作区内。")
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = Path(tempfile.mkdtemp(prefix=".art-restore-", dir=target.parent))
        try:
            for path, raw in files.items():
                destination = staged.joinpath(*PurePosixPath(path).parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(raw)
            with closing(sqlite3.connect(staged / DB_NAME)) as db, db:
                db.row_factory = sqlite3.Row
                db.executescript(SCHEMA)
                db.execute("PRAGMA foreign_keys=ON")
                epoch = new_id("ws")
                db.execute("UPDATE meta SET value=? WHERE key='epoch'", (epoch,))
                pending = _block_pending(db)
                db.execute(
                    "INSERT INTO lifecycle_maintenance VALUES(?,?,?,?)",
                    (new_id("maintenance"), "restored", serialize({"from_epoch": manifest.get("store_epoch"),
                     "package_sha256": sha(data), "pending": pending}), timestamp()),
                )
                db.commit()
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            if target.exists():
                target.rmdir()  # Recheck empty immediately before final publication.
            staged.rename(target)
            return {"data_root": str(target), "store_epoch": epoch, "pending_reconciliation": pending,
                    "credentials_restored": False, "dispatch_resumed": False}
        finally:
            if staged.exists():
                shutil.rmtree(staged)

    def pending_reconciliation(self):
        with self.workspace.transaction() as db:
            return [dict(row) | {"payload": json.loads(row["payload"])} for row in db.execute(
                "SELECT * FROM lifecycle_reconciliation WHERE state='needs_review' ORDER BY kind,entity_id")]

    def space(self):
        with self.workspace.transaction() as db:
            protected = referenced_blobs(db)
            archives = [dict(r) for r in db.execute("SELECT * FROM lifecycle_projects WHERE archived_at IS NOT NULL")]
        totals = {"referenced_blobs": 0, "unreferenced_blobs": 0, "database": 0, "cache": 0, "trash": 0}
        counts = {"referenced_blobs": 0, "unreferenced_blobs": 0}
        for path in (self.workspace.root / "blobs").glob("*/*"):
            if path.is_file() and path.resolve().is_relative_to(self.workspace.root) and HASH.fullmatch(path.name):
                key = "referenced_blobs" if path.name in protected else "unreferenced_blobs"
                totals[key] += path.stat().st_size
                counts[key] += 1
        for filename in (DB_NAME, DB_NAME + "-wal", DB_NAME + "-shm"):
            file = self.workspace.root / filename
            if file.is_file():
                totals["database"] += file.stat().st_size
        for area in ("cache", "trash"):
            directory = self.workspace.root / area
            totals[area] = sum(p.stat().st_size for p in directory.rglob("*")
                               if p.is_file() and p.resolve().is_relative_to(self.workspace.root))
        usage = shutil.disk_usage(self.workspace.root)
        return {"bytes": totals, "counts": counts, "free_bytes": usage.free,
                "archived_projects": archives, "cleanup_retention_seconds": 7 * 86400}

    def cleanup_preview(self, minimum_age_seconds=3600):
        if not isinstance(minimum_age_seconds, int) or minimum_age_seconds < 3600:
            raise WorkbenchError(422, "invalid_cleanup_age", "未登记文件至少保留一小时再清理。")
        with self.workspace.transaction() as db:
            protected = referenced_blobs(db)
        now = time.time()
        candidates = []
        for path in (self.workspace.root / "blobs").glob("*/*"):
            if (path.is_file() and path.resolve().is_relative_to(self.workspace.root) and HASH.fullmatch(path.name)
                    and path.name not in protected and now - path.stat().st_mtime >= minimum_age_seconds):
                candidates.append({"sha256": path.name, "bytes": path.stat().st_size})
        return {"candidates": candidates, "reclaimable_bytes": sum(c["bytes"] for c in candidates),
                "retention_seconds": 7 * 86400, "minimum_age_seconds": minimum_age_seconds,
                "protected_policy": "all_registered_versions_and_references",
                "action": "move_to_retained_trash"}

    def cleanup(self, key, digests):
        if not isinstance(digests, list) or any(not isinstance(h, str) or not HASH.fullmatch(h) for h in digests):
            raise WorkbenchError(422, "invalid_cleanup_list", "清理对象需要有效的文件指纹列表。")
        requested = sorted(set(digests))
        with self._media_guard():
            def apply(db):
                protected = referenced_blobs(db)
                moved, skipped = [], []
                for digest in requested:
                    source = self.workspace.blob_path(digest)
                    if digest in protected:
                        skipped.append({"sha256": digest, "reason": "referenced"})
                        continue
                    if not source.is_file():
                        skipped.append({"sha256": digest, "reason": "already_absent"})
                        continue
                    if time.time() - source.stat().st_mtime < 3600:
                        skipped.append({"sha256": digest, "reason": "recent_file"})
                        continue
                    target = self.workspace.root / "trash" / digest
                    if not target.resolve().is_relative_to(self.workspace.root):
                        raise WorkbenchError(409, "invalid_trash", "回收区指向工作区外。")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not target.exists():
                        source.rename(target)
                    else:
                        if sha(target.read_bytes()) != digest:
                            raise WorkbenchError(409, "damaged_trash", "回收区的同名文件校验失败。")
                        source.unlink()
                    db.execute("INSERT OR IGNORE INTO lifecycle_trash VALUES(?,?,?)",
                               (digest, time.time(), time.time() + 7 * 86400))
                    moved.append(digest)
                result = {"moved": moved, "skipped": skipped, "retention_seconds": 7 * 86400}
                db.execute("INSERT INTO lifecycle_maintenance VALUES(?,?,?,?)",
                           (new_id("maintenance"), "cleanup", serialize(result), timestamp()))
                return result
            return self.workspace.command("lifecycle.cleanup", key, {"digests": requested}, apply)

    def purge_preview(self):
        with self.workspace.transaction() as db:
            protected = referenced_blobs(db)
            rows = db.execute("SELECT * FROM lifecycle_trash WHERE expires_at<=?", (time.time(),)).fetchall()
        files = []
        for row in rows:
            path = self.workspace.root / "trash" / row["digest"]
            if row["digest"] not in protected and path.resolve().is_relative_to(self.workspace.root) and path.is_file():
                files.append({"sha256": row["digest"], "bytes": path.stat().st_size, "expires_at": row["expires_at"]})
        return {"candidates": files, "reclaimable_bytes": sum(f["bytes"] for f in files),
                "requires_confirmation": True, "permanent": True}

    def purge(self, key, digests, confirmed=False):
        if confirmed is not True:
            raise WorkbenchError(409, "permanent_cleanup_not_confirmed", "请明确确认永久清理的文件范围。")
        if not isinstance(digests, list) or any(not isinstance(h, str) or not HASH.fullmatch(h) for h in digests):
            raise WorkbenchError(422, "invalid_cleanup_list", "清理对象需要有效的文件指纹列表。")
        requested = sorted(set(digests))
        with self._media_guard():
            def apply(db):
                protected = referenced_blobs(db)
                deleted, skipped = [], []
                for digest in requested:
                    row = db.execute("SELECT * FROM lifecycle_trash WHERE digest=?", (digest,)).fetchone()
                    path = self.workspace.root / "trash" / digest
                    if digest in protected:
                        skipped.append({"sha256": digest, "reason": "referenced"})
                    elif row is None or row["expires_at"] > time.time():
                        skipped.append({"sha256": digest, "reason": "retention_not_elapsed"})
                    elif not path.resolve().is_relative_to(self.workspace.root):
                        raise WorkbenchError(409, "invalid_trash", "回收区指向工作区外。")
                    else:
                        if path.is_file():
                            if sha(path.read_bytes()) != digest:
                                raise WorkbenchError(409, "damaged_trash", "回收区文件校验失败。")
                            path.unlink()
                        db.execute("DELETE FROM lifecycle_trash WHERE digest=?", (digest,))
                        deleted.append(digest)
                result = {"deleted": deleted, "skipped": skipped, "permanent": True}
                db.execute("INSERT INTO lifecycle_maintenance VALUES(?,?,?,?)",
                           (new_id("maintenance"), "permanent_cleanup", serialize(result), timestamp()))
                return result
            return self.workspace.command("lifecycle.purge", key, {"digests": requested, "confirmed": True}, apply)

    def restore_trash(self, key, digest):
        if not isinstance(digest, str) or not HASH.fullmatch(digest):
            raise WorkbenchError(422, "invalid_blob", "需要有效的文件指纹。")
        target = self.workspace.root / "trash" / digest
        if not target.resolve().is_relative_to(self.workspace.root) or not target.is_file():
            raise WorkbenchError(404, "trash_missing", "回收区没有这份文件。")
        data = target.read_bytes()
        if sha(data) != digest:
            raise WorkbenchError(409, "damaged_trash", "回收区文件校验失败。")
        with self._media_guard():
            self.workspace.put_blob(data)
            return self.workspace.command("lifecycle.restore-trash", key, {"digest": digest},
                                          lambda db: {"restored": digest})

    def archive(self, key, project_id, archived=True):
        if type(archived) is not bool:
            raise WorkbenchError(422, "invalid_archive", "归档状态需要 true 或 false。")
        def apply(db):
            if not db.execute("SELECT id FROM projects WHERE id=?", (project_id,)).fetchone():
                raise WorkbenchError(404, "project_not_found", "没有找到该项目。")
            db.execute(
                """INSERT INTO lifecycle_projects VALUES(?,?)
                   ON CONFLICT(project_id) DO UPDATE SET archived_at=excluded.archived_at""",
                (project_id, timestamp() if archived else None),
            )
            event(db, project_id, "project.archived" if archived else "project.unarchived", project_id)
            return {"project_id": project_id, "archived": archived}
        return self.workspace.command(f"{project_id}.archive", key, {"archived": archived}, apply)

    def export_project(self, project_id):
        with self._media_guard(), self.workspace.transaction(write=True) as db:
            project = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
            if project is None:
                raise WorkbenchError(404, "project_not_found", "没有找到该项目。")
            # Traverse FK descendants; no account credentials or command replay
            # authority moves with a portable project.
            excluded = {"meta", "commands", "connections", "connection_versions", "connection_checks", "manifests",
                        "lifecycle_packages", "lifecycle_maintenance", "lifecycle_reconciliation", "project_locations", "imported_links",
                        "game_deployments", "game_delivery_files"}
            tables, remaining = {}, {}
            for table in _tables(db):
                if table not in excluded and not table.startswith("knowledge_search"):
                    remaining[table] = [dict(r) for r in db.execute(f'SELECT * FROM "{table}"')]
            identifiers = {project_id}
            legacy_scopes = set()
            while True:
                changes = 0
                for table, rows in remaining.items():
                    chosen = []
                    for row in rows:
                        if table == "projects":
                            include = row.get("id") == project_id
                        elif table in ("method_packages", "method_defaults"):
                            include = row.get("project_scope") == project_id
                        elif "project_id" in row:
                            include = row["project_id"] == project_id
                        elif table in ("lifecycle_legacy_files", "lifecycle_legacy_records"):
                            include = (row.get("source_id"), row.get("conversation_id")) in legacy_scopes
                        else:
                            include = any(value in identifiers for col, value in row.items()
                                          if col.endswith("_id") and isinstance(value, str))
                        if include:
                            chosen.append(row)
                    if chosen:
                        changes += len(chosen)
                        tables.setdefault(table, []).extend(chosen)
                        identifiers.update(r["id"] for r in chosen if isinstance(r.get("id"), str))
                        if table == "lifecycle_legacy_scopes":
                            legacy_scopes.update((r["source_id"], r["conversation_id"]) for r in chosen)
                        remaining[table] = [r for r in rows if r not in chosen]
                if not changes:
                    break
            blobs = set()
            for table, rows in tables.items():
                for row in rows:
                    for col, value in row.items():
                        if table != "lifecycle_legacy_records":
                            blobs.update(_content_digests(value, col))
            requirements = _safe_connection_requirements(db, tables) if "connection_versions" in _tables(db) else []
            payload = {"schema_version": PACKAGE_SCHEMA, "database_schema": db.execute("PRAGMA user_version").fetchone()[0],
                       "project": dict(project), "tables": tables, "connection_requirements": requirements,
                       "credentials_included": False}
            files = {"project.json": (serialize(payload) + "\n").encode("utf-8")}
            for digest in sorted(blobs):
                files[f"blobs/{digest[:2]}/{digest}"] = self.workspace.read_blob(digest)
            return pack("art-project", files, database_schema=payload["database_schema"],
                        project={"id": project_id, "title": project["title"]},
                        created_at=timestamp(), credentials_included=False)

    @staticmethod
    def _validate_project(manifest, files):
        if manifest.get("kind") != "art-project" or "project.json" not in files:
            raise WorkbenchError(415, "not_project_package", "请选择可迁移的美术项目包。")
        content = _json(files["project.json"])
        if (content.get("schema_version") != PACKAGE_SCHEMA or not isinstance(content.get("project"), dict)
                or not isinstance(content.get("tables"), dict)
                or type(content.get("database_schema")) is not int
                or content["database_schema"] > SCHEMA_VERSION):
            raise WorkbenchError(409, "unsupported_project_schema", "项目包版本与当前工作台不兼容。")
        project = content["project"]
        if not isinstance(project.get("id"), str) or not isinstance(project.get("title"), str):
            raise WorkbenchError(422, "invalid_project_package", "项目包缺少项目身份。")
        projects = content["tables"].get("projects")
        if not isinstance(projects, list) or len(projects) != 1 or projects[0] != project:
            raise WorkbenchError(422, "mixed_project_package", "项目包必须恰好包含清单声明的一个项目。")
        forbidden = {"meta", "commands", "connections", "connection_versions", "connection_checks", "sqlite_sequence",
                     "manifests", "lifecycle_packages", "lifecycle_maintenance", "lifecycle_reconciliation", "project_locations", "imported_links",
                     "game_deployments", "game_delivery_files"}
        for table, rows in content["tables"].items():
            if (not IDENT.fullmatch(table) or table in forbidden or table.startswith("knowledge_search") or not isinstance(rows, list)
                    or any(not isinstance(r, dict) or any(not IDENT.fullmatch(k) for k in r) for r in rows)):
                raise WorkbenchError(422, "invalid_project_package", "项目包含有不允许的表或字段。")
            for row in rows:
                if row.get("project_id", project["id"]) not in (None, project["id"]):
                    raise WorkbenchError(422, "mixed_project_package", "项目包混入了其它项目的数据。")
                if table in ("method_packages", "method_defaults") and row.get("project_scope") != project["id"]:
                    raise WorkbenchError(422, "mixed_project_package", "项目方法必须属于包中声明的项目，不能导入全局或其它项目方法。")
                for col, value in row.items():
                    for digest in (() if table == "lifecycle_legacy_records" else _content_digests(value, col)):
                        if f"blobs/{digest[:2]}/{digest}" not in files:
                            raise WorkbenchError(422, "incomplete_project", "项目包缺少源或产物。", sha256=digest)
        for path, raw in files.items():
            if path == "project.json":
                continue
            digest = path.rsplit("/", 1)[-1]
            if not HASH.fullmatch(digest) or path != f"blobs/{digest[:2]}/{digest}" or sha(raw) != digest:
                raise WorkbenchError(422, "invalid_project_layout", "项目受管文件路径或指纹不匹配。")
        tables = content["tables"]
        assets = {row["id"]: row for row in tables.get("assets", [])}
        versions = {row["id"]: row for row in tables.get("versions", [])}
        conversations = {row["id"]: row for row in tables.get("conversations", [])}
        messages = {row["id"]: row for row in tables.get("messages", [])}
        for version in versions.values():
            parent = versions.get(version.get("parent_id"))
            if (version.get("asset_id") not in assets
                    or (version.get("parent_id") and (parent is None or parent["asset_id"] != version["asset_id"]))):
                raise WorkbenchError(422, "invalid_project_lineage", "项目的版本来源链不完整或跨作品。")
        for msg in messages.values():
            parent = messages.get(msg.get("parent_id"))
            if (msg.get("conversation_id") not in conversations
                    or (msg.get("parent_id") and (parent is None or parent["conversation_id"] != msg["conversation_id"]))):
                raise WorkbenchError(422, "invalid_project_messages", "项目的消息树不完整或跨会话。")
        for conv in conversations.values():
            if conv.get("head_id") and (
                conv["head_id"] not in messages or messages[conv["head_id"]]["conversation_id"] != conv["id"]
            ):
                raise WorkbenchError(422, "invalid_project_messages", "项目的会话当前位置不完整。")
        for adoption in tables.get("adoption", []):
            adopted = versions.get(adoption.get("version_id"))
            if adopted is None or adopted["asset_id"] != adoption.get("asset_id"):
                raise WorkbenchError(422, "invalid_project_adoption", "项目的采用记录指向错误作品。")
        characters = {row["id"] for row in tables.get("project_characters", [])}
        batches = {row["id"] for row in tables.get("import_batches", [])}
        works = {row["id"] for row in tables.get("work_orders", [])}
        for table in ("asset_classifications", "project_materials", "import_batch_items", "version_annotations",
                      "art_handoffs", "character_setting_reviews"):
            for row in tables.get(table, []):
                for column, scope in (("asset_id", assets), ("character_id", characters), ("batch_id", batches),
                                      ("work_id", works), ("version_id", versions), ("in_game_version_id", versions),
                                      ("setting_version_id", versions), ("affected_version_id", versions)):
                    target = row.get(column)
                    if target is not None and (not isinstance(target,str) or target not in scope):
                        raise WorkbenchError(422, "invalid_project_art_links", "项目包包含指向其他项目的作品或制作引用。")
        return content

    def import_project(self, key, data, title=None):
        from .service import label
        manifest, files = unpack(data)
        content = self._validate_project(manifest, files)
        if title is not None:
            title = label(title, "项目名称", 80)
        package_digest = sha(data)
        with self._media_guard():
            with self.workspace.transaction() as db:
                prior = db.execute(
                    "SELECT project_id FROM lifecycle_packages WHERE digest=? AND kind='art-project'", (package_digest,),
                ).fetchone()
                if prior:
                    return {"project_id": prior["project_id"], "already_imported": True, "sha256": package_digest}
                local = set(_tables(db))
                unknown = set(content["tables"]) - local
                if unknown:
                    raise WorkbenchError(409, "project_features_unavailable", "请升级程序后导入含新功能的项目。",
                                         tables=sorted(unknown))
                for table, rows in content["tables"].items():
                    allowed = set(_columns(db, table))
                    for row in rows:
                        if not set(row) <= allowed:
                            raise WorkbenchError(409, "project_fields_unavailable", "本机缺少项目字段，请先升级。",
                                                 table=table, fields=sorted(set(row) - allowed))
            for path, raw in files.items():
                if path.startswith("blobs/"):
                    self.workspace.put_blob(raw)
            mapping = {}
            for table, rows in content["tables"].items():
                # Executor/pack names are stable definition identities, not
                # mutable object IDs. Remapping them breaks stage discovery.
                if table in ("method_packages", "method_publications"):
                    continue
                for row in rows:
                    old = row.get("id")
                    if isinstance(old, str):
                        prefix = old.split("_", 1)[0]
                        if not re.fullmatch(r"[a-z]+", prefix):
                            prefix = "imported"
                        mapping.setdefault(old, new_id(prefix))
            original_project = content["project"]["id"]
            if original_project not in mapping:
                raise WorkbenchError(422, "invalid_project_package", "项目包缺少项目记录。")
            project_id = mapping[original_project]
            for row in content["tables"].get("lifecycle_legacy_scopes", []):
                mapping[row["source_id"]] = sha((row["source_id"] + project_id).encode("utf-8"))

            def remap(value, field=None):
                if field in PORTABLE_TEXT:
                    return value
                if isinstance(value, str):
                    if value in mapping:
                        return mapping[value]
                    if value[:1] in ("[", "{"):
                        try:
                            return serialize(remap(json.loads(value)))
                        except (ValueError, RecursionError):
                            pass
                    return value
                if isinstance(value, list):
                    return [remap(v) for v in value]
                if isinstance(value, dict):
                    return {k: remap(v, k) for k, v in value.items()}
                return value

            checkpoints = {}
            for source in content["tables"].get("agent_steps", []):
                digest = source.get("response_blob")
                if not isinstance(digest, str) or not HASH.fullmatch(digest):
                    raise WorkbenchError(422, "invalid_agent_checkpoint", "项目包的 Agent 断点缺少回执指纹。")
                original = files[f"blobs/{digest[:2]}/{digest}"]
                mapped = _checkpoint_response(original, mapping)
                checkpoints[(source["turn_id"], source["step_no"])] = (digest, self.workspace.put_blob(mapped))

            def apply(db):
                db.execute("PRAGMA defer_foreign_keys=ON")
                connection_targets = _equivalent_chat_connections(
                    self.workspace, db, content.get("connection_requirements", []),
                )
                local_connections = {r[0] for r in db.execute("SELECT id FROM connections")}
                for table, rows in content["tables"].items():
                    for source in rows:
                        row = {name: remap(value, name) for name, value in source.items()}
                        if table == "projects" and title:
                            row["title"] = title
                        if table == "events":
                            row.pop("seq", None)
                        if table == "method_publications" and db.execute(
                            "SELECT 1 FROM method_publications WHERE id=? AND rev=?", (row["id"], row["rev"])
                        ).fetchone():
                            original_rev = row["rev"]
                            row["rev"] = db.execute(
                                "SELECT COALESCE(MAX(rev),0)+1 FROM method_publications WHERE id=?", (row["id"],)
                            ).fetchone()[0]
                            db.execute("INSERT INTO lifecycle_reconciliation(kind,entity_id,payload,state) VALUES(?,?,?,'mapped')",
                                       ("method_publication_mapped", project_id + ":" + row["id"] + ":" + str(row["rev"]),
                                        serialize({"source_project_id": original_project, "project_id": project_id,
                                                   "method": row["id"], "source_rev": original_rev, "rev": row["rev"]})))
                        if "state" in row and row["state"] in PENDING_STATES:
                            row["state"] = ("cancelled" if table == "external_requests" and source["state"] == "prepared" else
                                            "acceptance_unknown" if table == "external_requests" else
                                            "interrupted" if table in ("chat_turns", "messages") else "failed")
                            if "error_code" in row:
                                row["error_code"] = "imported_needs_review"
                            if "error_message" in row:
                                row["error_message"] = "项目导入后需核对原任务；没有重派发。"
                        if table == "chat_turns" and row["state"] in ("interrupted", "blocked", "stopped", "failed"):
                            required = source.get("connection_id"), source.get("connection_rev")
                            if target := connection_targets.get(required):
                                row["connection_id"], row["connection_rev"] = target
                            elif required[0]:
                                # Never silently run with a different default. Use
                                # a non-existent id if the imported id happens to
                                # collide with an incompatible local connection.
                                if required[0] in local_connections:
                                    row["connection_id"] = new_id("connection")
                                row["error"] = serialize({"code": "connection_mapping_required",
                                                          "message": "原模型连接尚未接续，已有结果可读；未重派发。"})
                        if table == "agent_steps":
                            original_blob, mapped_blob = checkpoints[(source["turn_id"], source["step_no"])]
                            row["response_blob"] = mapped_blob
                            if mapped_blob != original_blob:
                                db.execute(
                                    """INSERT INTO lifecycle_reconciliation(kind,entity_id,payload,state)
                                       VALUES('agent_step_mapped',?,?,'mapped')""",
                                    (row["turn_id"] + ":" + str(row["step_no"]), serialize(
                                        {"turn_id": row["turn_id"], "step_no": row["step_no"],
                                         "source_response_blob": original_blob, "response_blob": mapped_blob})),
                                )
                        names = list(row)
                        columns = ",".join(f'"{name}"' for name in names)
                        marks = ",".join("?" for _ in names)
                        db.execute(f'INSERT INTO "{table}" ({columns}) VALUES ({marks})', tuple(row.values()))
                        if table == "method_packages":
                            from .method_packs import MethodPacks
                            MethodPacks.index(db, project_id, _json(self.workspace.read_blob(row["blob"])), row["blob"])
                        elif table == "method_publications" and row["verified"]:
                            detail = _json(row["detail"])
                            db.execute("INSERT INTO knowledge_search(key,project_scope,text) VALUES(?,?,?)",
                                       (serialize([project_id, "note:" + row["id"], str(row["rev"])]), project_id,
                                        detail["notes"] + " " + row["id"]))
                        if source.get("state") in PENDING_STATES and row.get("id"):
                            db.execute(
                                "INSERT OR REPLACE INTO lifecycle_reconciliation(kind,entity_id,payload) VALUES(?,?,?)",
                                (table, row["id"], serialize({"original": source, "remapped": row})),
                            )
                db.execute("INSERT INTO lifecycle_packages VALUES(?,?,?,?)",
                           (package_digest, project_id, "art-project", timestamp()))
                db.executemany("INSERT INTO imported_links VALUES(?,?,?)", ((project_id, old, new) for old, new in mapping.items()
                               if re.fullmatch(r"(?:project|asset|version|conversation|message|work)_[a-f0-9]{32}", old)))
                unused = sum(1 for source in content["tables"].get("external_requests", [])
                             if source.get("state") == "prepared")
                if unused and "project_limits" in content["tables"]:
                    db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-?) WHERE project_id=?",
                               (unused, project_id))
                event(db, project_id, "project.imported", project_id, source_project_id=original_project)
                return {"project_id": project_id, "sha256": package_digest, "already_imported": False,
                        "id_map": mapping, "requires_connections": content.get("connection_requirements", []),
                        "dispatch_resumed": False}
            try:
                return self.workspace.command("lifecycle.import-project", key,
                                              {"sha256": package_digest, "title": title}, apply)
            except sqlite3.IntegrityError as exc:
                raise WorkbenchError(409, "project_relation_conflict",
                                     "项目包的对象关系不完整或与本机冲突，未导入。") from exc

    def checkout(self, key, version_id):
        from .service import adoption_for, version_for
        with self._media_guard():
            with self.workspace.transaction() as db:
                version = dict(version_for(db, version_id))
                adoption = adoption_for(db, version["asset_id"])
                extra = (db.execute("SELECT * FROM version_metadata WHERE version_id=?", (version_id,)).fetchone()
                         if "version_metadata" in _tables(db) else None)
            data = self.workspace.read_blob(version["blob"])
            with open_png(data):
                pass
            checkout_id = new_id("checkout")
            contents, format_name, media = {"source.png": data}, "png", None
            if extra:
                file_map = _json(extra["files"])
                media = _json(extra["detail"])
                plain_import = media.get("method") == "import.png" and file_map == {"source.png": version["blob"]}
                if file_map and not plain_import:
                    contents = {}
                    for name, digest in file_map.items():
                        _safe_path(name)
                        if not isinstance(digest, str) or not HASH.fullmatch(digest):
                            raise WorkbenchError(409, "source_manifest_invalid", "可编辑源文件清单损坏。")
                        contents["files/" + name] = self.workspace.read_blob(digest)
                    primary = media.get("primary_file", "primary.png")
                    if contents.get("files/" + primary) != data:
                        raise WorkbenchError(409, "source_primary_mismatch", "源工程主图与版本预览不一致。")
                    format_name = "art-source-files"
            package = pack("art-checkout", contents, checkout_id=checkout_id,
                           project_id=version["project_id"], asset_id=version["asset_id"],
                           base_version_id=version_id, adoption_rev=adoption["adoption_rev"],
                           format=format_name, media_kind=extra["kind"] if extra else "image",
                           media=media, created_at=timestamp())
            package_blob = self.workspace.put_blob(package)

            def apply(db):
                db.execute(
                    """INSERT INTO lifecycle_checkouts
                       (id,project_id,asset_id,base_version_id,adoption_rev,source_blob,package_blob,state,created_at)
                       VALUES(?,?,?,?,?,?,?,'open',?)""",
                    (checkout_id, version["project_id"], version["asset_id"], version_id, adoption["adoption_rev"],
                     version["blob"], package_blob, timestamp()),
                )
                event(db, version["project_id"], "asset.checked_out", version["asset_id"],
                      checkout_id=checkout_id, base_version_id=version_id)
                return {"checkout_id": checkout_id, "project_id": version["project_id"],
                        "asset_id": version["asset_id"], "base_version_id": version_id,
                        "adoption_rev": adoption["adoption_rev"], "package_sha256": package_blob,
                        "format": format_name, "source_sha256": version["blob"]}
            return self.workspace.command(f"{version_id}.checkout", key, {"version_id": version_id}, apply)

    def checkout_package(self, checkout_id):
        with self.workspace.transaction() as db:
            row = db.execute("SELECT package_blob FROM lifecycle_checkouts WHERE id=?", (checkout_id,)).fetchone()
            if row is None:
                raise WorkbenchError(404, "checkout_not_found", "没有找到该签出记录。")
        return self.workspace.read_blob(row["package_blob"])

    @staticmethod
    def _validate_checkout(manifest, files):
        if manifest.get("kind") != "art-checkout" or not isinstance(manifest.get("checkout_id"), str):
            raise WorkbenchError(422, "invalid_checkout_package", "签出包格式或身份无效。")
        if manifest.get("format") == "png":
            if set(files) != {"source.png"}:
                raise WorkbenchError(422, "invalid_checkout_package", "PNG 签出包文件不完整。")
            with open_png(files["source.png"]):
                pass
            return
        if manifest.get("format") != "art-source-files" or not isinstance(manifest.get("media"), dict):
            raise WorkbenchError(422, "invalid_checkout_package", "此签出包没有可识别的源格式。")
        if not files or any(not name.startswith("files/") for name in files):
            raise WorkbenchError(422, "invalid_checkout_package", "源文件必须位于包内的 files 目录。")
        detail = manifest["media"]
        primary = detail.get("primary_file", "primary.png")
        _safe_path(primary)
        if "files/" + primary not in files:
            raise WorkbenchError(422, "checkout_primary_missing", "导回工程缺少主图。")
        with open_png(files["files/" + primary]):
            pass
        for frame in detail.get("frames", []):
            if not isinstance(frame, dict) or not isinstance(frame.get("file"), str):
                raise WorkbenchError(422, "checkout_sequence_invalid", "导回序列清单无效。")
            _safe_path(frame["file"])
            frame_data = files.get("files/" + frame["file"])
            if frame_data is None or sha(frame_data) != frame.get("sha256"):
                raise WorkbenchError(422, "checkout_frame_mismatch", "导回帧与序列清单不一致。", file=frame["file"])
        # Source/recipe/rig JSON is preserved, not flattened into a single PNG.
        for name in ("source_recipe",):
            if detail.get(name):
                _safe_path(detail[name])
                if "files/" + detail[name] not in files:
                    raise WorkbenchError(422, "checkout_source_missing", "导回工程缺少可编辑配方。")

    @staticmethod
    def _native_checkout(manifest, files):
        detail = manifest.get("media") or {}
        if detail.get("native_effect_files") and detail.get("effect_recipe_file") == "effect-recipe.json":
            declared = ["files/" + name for name in detail["native_effect_files"] if isinstance(name, str)]
            dependencies = sorted(path for path in files if path.startswith("files/effekseer/Effects/"))
            if declared and all(name in dependencies for name in declared):
                return "effekseer", tuple(dict.fromkeys([*declared, *dependencies]))
        professional = detail.get("professional_source") or detail.get("tiled_map")
        if not isinstance(professional, str) or "files/" + professional not in files:
            return None
        path = PurePosixPath("files") / professional
        if path.suffix in (".ase", ".aseprite"):
            return "aseprite", (str(path),)
        if detail.get("kind") == "tilemap" and path.suffix in (".tmj", ".json"):
            try:
                tilemap = json.loads(files[str(path)])
                tileset = path.with_name(tilemap["tilesets"][0]["source"])
                image = tileset.with_name(json.loads(files[str(tileset)])["image"])
                files[str(image)]
            except (KeyError, ValueError, IndexError, TypeError, AttributeError):
                raise WorkbenchError(422, "checkout_source_missing", "签出包中的 Tiled 地图、图集说明和 PNG 必须在同一目录。") from None
            return "tiled", tuple(map(str, (path, tileset, image)))
        return None

    @staticmethod
    def _recompile_native(native, files, original):
        from .pipeline_media import execute
        kind, paths = native
        if kind == "aseprite":
            structure = original["media"].get("aseprite", {})
            return execute("source.aseprite_import@1", {"source": files[paths[0]]}, {
                "required_tags": [item["name"] for item in structure.get("tags", [])],
                "required_slices": [item["name"] for item in structure.get("slices", [])],
            })
        if kind == "effekseer":
            from .pipeline_effekseer import return_native
            contents = {name.removeprefix("files/"): files[name] for name in (*paths, "files/effect-recipe.json")}
            return return_native(contents, original["media"])
        keys = tuple(path.removeprefix("files/") for path in paths)
        return execute("source.tiled_import@1", dict(zip(keys, (files[path] for path in paths))), dict(
            zip(("map_key", "tileset_key", "atlas_key"), keys)))

    def checkin(self, key, checkout_id, data):
        from .service import adoption_for
        original, before = unpack(self.checkout_package(checkout_id))
        native = self._native_checkout(original, before)
        validated = "file_integrity_primary_and_declared_frames"
        source_package, source_files = None, None
        if data.startswith(b"PK"):
            source_package, files = unpack(data)
            if any(source_package.get(field) != original.get(field) for field in (
                "checkout_id", "format", "media_kind", "project_id", "asset_id", "base_version_id", "adoption_rev"
            )):
                raise WorkbenchError(409, "checkout_identity_mismatch", "导回文件属于另一次签出。")
            if not set(before) <= set(files):
                raise WorkbenchError(422, "checkout_source_missing", "签出包缺少依赖；请保留其原文件结构。")
            if native and any(files[path] != before[path] for path in native[1]):
                result = self._recompile_native(native, files, original)
                source_package = {**original, "media": result.metadata}
                files = {"files/" + name: raw for name, raw in result.files.items()}
                validated = "native_source_recompiled"
            self._validate_checkout(source_package, files)
            if source_package["format"] == "art-source-files":
                source_files = {name.removeprefix("files/"): raw for name, raw in files.items()}
                data = source_files[source_package["media"].get("primary_file", "primary.png")]
            else:
                data = files["source.png"]
        elif native and (data[4:6] == b"\xe0\xa5" if native[0] == "aseprite" else
                         data[:4] == b"EFKE" if native[0] == "effekseer"
                         and len(original["media"].get("native_effect_files", [])) == 1 else
                         data.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"{") if native[0] == "tiled" else False):
            result = self._recompile_native(native, {**before, native[1][0]: data}, original)
            source_package, source_files = {**original, "media": result.metadata}, result.files
            data, validated = result.files[result.primary_file], "native_source_recompiled"
        elif original["format"] != "png" and (native or original["media_kind"] != "image"):
            raise WorkbenchError(422, "checkout_source_required", "这份版本包含可编辑结构；请导回原生改稿或完整签出 ZIP。")
        with open_png(data) as image:
            width, height = image.size
        with self._media_guard():
            blob = self.workspace.put_blob(data)
            file_blobs = ({name: self.workspace.put_blob(raw) for name, raw in source_files.items()}
                          if source_files else None)

            def apply(db):
                checkout = db.execute("SELECT * FROM lifecycle_checkouts WHERE id=?", (checkout_id,)).fetchone()
                if checkout is None:
                    raise WorkbenchError(404, "checkout_not_found", "没有找到该签出记录。")
                if checkout["state"] != "open":
                    if checkout["imported_version_id"]:
                        returned = db.execute("SELECT blob FROM versions WHERE id=?",
                                              (checkout["imported_version_id"],)).fetchone()
                        previous_files = db.execute("SELECT files FROM version_metadata WHERE version_id=?",
                                                    (checkout["imported_version_id"],)).fetchone()
                        if returned and returned["blob"] == blob and (
                            (file_blobs is None and previous_files is None)
                            or (file_blobs is not None and previous_files and _json(previous_files["files"]) == file_blobs)
                        ):
                            return {"checkout_id": checkout_id, "version_id": checkout["imported_version_id"],
                                    "already_imported": True}
                    raise WorkbenchError(409, "checkout_closed", "该签出已关闭。")
                current = adoption_for(db, checkout["asset_id"])
                if current["adoption_rev"] != checkout["adoption_rev"]:
                    raise WorkbenchError(412, "checkout_adoption_changed",
                                         "签出后已采用版本发生变化。请比较原基底和当前版本后重新签出。",
                                         current_adoption_rev=current["adoption_rev"],
                                         expected_adoption_rev=checkout["adoption_rev"])
                if source_package and any(source_package.get(field) != checkout[field] for field in (
                    "project_id", "asset_id", "base_version_id", "adoption_rev"
                )):
                    raise WorkbenchError(409, "checkout_identity_mismatch", "签出包基底或目标不一致。")
                version_id = new_id("version")
                db.execute(
                    """INSERT INTO versions(id,asset_id,parent_id,work_id,width,height,blob,bytes,created_at)
                       VALUES(?,?,?,NULL,?,?,?,?,?)""",
                    (version_id, checkout["asset_id"], checkout["base_version_id"], width, height,
                     blob, len(data), timestamp()),
                )
                db.execute("UPDATE lifecycle_checkouts SET state='returned',imported_version_id=? WHERE id=?",
                           (version_id, checkout_id))
                if source_files:
                    detail = dict(source_package["media"])
                    detail["external_roundtrip"] = {
                        "checkout_id": checkout_id, "base_version_id": checkout["base_version_id"],
                        "validated": validated,
                    }
                    db.execute(
                        "INSERT INTO version_metadata(version_id,kind,detail,files) VALUES(?,?,?,?)",
                        (version_id, source_package.get("media_kind", "image"), serialize(detail), serialize(file_blobs)),
                    )
                event(db, checkout["project_id"], "asset.checked_in", checkout["asset_id"],
                      version_id=version_id, base_version_id=checkout["base_version_id"], checkout_id=checkout_id)
                return {"checkout_id": checkout_id, "version_id": version_id,
                        "asset_id": checkout["asset_id"], "base_version_id": checkout["base_version_id"],
                        "already_imported": False}
            return self.workspace.command(f"{checkout_id}.checkin", key,
                                          {"sha256": blob, "files": file_blobs,
                                           "media": source_package.get("media") if source_package else None}, apply)
