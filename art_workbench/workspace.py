"""Workspace boundary, immutable blobs, and short SQLite transactions."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from threading import RLock
from uuid import uuid4

from .errors import WorkbenchError
from .schema import VERSION, upgrade

DB_NAME = "workbench.sqlite3"
LOCK_NAME = ".workbench.lock"
APPLICATION_ID = 0x41525457
SCHEMA_VERSION = VERSION
_guards: dict[str, RLock] = {}
_guards_lock = RLock()
SCHEMA = """
    CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS projects (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS assets (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
        name TEXT NOT NULL, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS work_orders (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
        base_version_id TEXT NOT NULL REFERENCES versions(id),
        method TEXT NOT NULL, params TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('queued','running','ready','failed')),
        attempt INTEGER NOT NULL DEFAULT 0, error_code TEXT, error_message TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS versions (
        id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES assets(id),
        parent_id TEXT REFERENCES versions(id), work_id TEXT UNIQUE REFERENCES work_orders(id),
        width INTEGER NOT NULL, height INTEGER NOT NULL, blob TEXT NOT NULL,
        bytes INTEGER NOT NULL, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS adoption (
        asset_id TEXT NOT NULL REFERENCES assets(id), slot TEXT NOT NULL,
        version_id TEXT NOT NULL REFERENCES versions(id), rev INTEGER NOT NULL,
        PRIMARY KEY (asset_id, slot)
    );
    CREATE TABLE IF NOT EXISTS adoption_history (
        asset_id TEXT NOT NULL, slot TEXT NOT NULL, rev INTEGER NOT NULL,
        version_id TEXT NOT NULL REFERENCES versions(id),
        created_at TEXT NOT NULL, PRIMARY KEY (asset_id, slot, rev)
    );
    CREATE TABLE IF NOT EXISTS deliveries (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
        version_id TEXT NOT NULL REFERENCES versions(id), blob TEXT NOT NULL,
        bytes INTEGER NOT NULL, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS commands (
        scope TEXT NOT NULL, key TEXT NOT NULL, hash TEXT NOT NULL, result TEXT NOT NULL,
        PRIMARY KEY (scope, key)
    );
    CREATE TABLE IF NOT EXISTS events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL REFERENCES projects(id),
        kind TEXT NOT NULL, entity_id TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS assets_project ON assets(project_id, created_at);
    CREATE INDEX IF NOT EXISTS versions_asset ON versions(asset_id, created_at);
    CREATE INDEX IF NOT EXISTS work_state ON work_orders(state, created_at);
    CREATE INDEX IF NOT EXISTS events_project ON events(project_id, seq);
"""


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def serialize(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def prepare_root(path: Path) -> Path:
    root = path.expanduser().resolve()
    if root.exists() and not root.is_dir():
        raise WorkbenchError(422, "workspace_not_directory", "数据位置不是目录。")
    if root.exists() and not (root / DB_NAME).is_file() and any(p.name != LOCK_NAME for p in root.iterdir()):
        raise WorkbenchError(409, "workspace_not_empty", "请选择新建的空目录或新版美术工作区。原目录没有改动。")
    root.mkdir(parents=True, exist_ok=True)
    return root


@contextmanager
def hold_workspace(root: Path):
    lock = root / LOCK_NAME
    if not lock.resolve().is_relative_to(root):
        raise WorkbenchError(409, "invalid_workspace", "工作区锁指向目录外。")
    with lock.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise WorkbenchError(409, "workspace_in_use", "此美术工作区已打开。请选择另一个目录或关闭原实例。") from exc
        yield


class Workspace:
    def __init__(self, root: Path):
        self.root = root
        with _guards_lock:
            self.media_guard = _guards.setdefault(str(root.resolve()), RLock())
        self.identity = sha(os.path.normcase(str(root)).encode("utf-8"))
        self.database = root / DB_NAME
        if not self.database.resolve().is_relative_to(root):
            raise WorkbenchError(409, "invalid_workspace", "工作区数据库指向目录外。")
        fresh = not self.database.exists()
        if not fresh:
            # Verify existing data before changing any SQLite settings.
            try:
                with self.connect(read_only=True) as db:
                    owned = db.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID
                    known = 1 <= db.execute("PRAGMA user_version").fetchone()[0] <= SCHEMA_VERSION
                if not (owned and known):
                    raise WorkbenchError(409, "unknown_workspace_schema", "此数据库不是当前版本可写的美术工作区。")
            except sqlite3.DatabaseError as exc:
                raise WorkbenchError(409, "invalid_workspace", "工作区数据库无法读取。原文件未改动。") from exc
        with self.connect() as db:
            if fresh:
                db.execute("PRAGMA journal_mode=WAL")
                epoch = new_id("ws")
                db.executescript(
                    "BEGIN IMMEDIATE;\n" + SCHEMA
                    + f"PRAGMA application_id={APPLICATION_ID};\nPRAGMA user_version=1;\n"
                    + f"INSERT INTO meta VALUES ('epoch', '{epoch}');\nCOMMIT;"
                )
            upgrade(db, db.execute("PRAGMA user_version").fetchone()[0])
            self.epoch = db.execute("SELECT value FROM meta WHERE key='epoch'").fetchone()[0]

    @contextmanager
    def connect(self, read_only: bool = False):
        target = self.database.as_uri() + "?mode=ro" if read_only else str(self.database)
        db = sqlite3.connect(target, uri=read_only, timeout=5, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self, write: bool = False):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def blob_path(self, digest: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise WorkbenchError(409, "invalid_blob", "文件指纹无效。")
        path = self.root / "blobs" / digest[:2] / digest
        if not path.resolve().is_relative_to(self.root):
            raise WorkbenchError(409, "invalid_blob", "受管文件指向工作区外。")
        return path

    def read_blob(self, digest: str) -> bytes:
        try:
            data = self.blob_path(digest).read_bytes()
        except OSError as exc:
            raise WorkbenchError(409, "missing_blob", "工作区缺少这份文件，原版本记录仍保留。") from exc
        if sha(data) != digest:
            raise WorkbenchError(409, "damaged_blob", "文件校验失败，原版本记录仍保留。")
        return data

    def require_space(self, minimum: int):
        free = shutil.disk_usage(self.root).free
        if free < minimum:
            raise WorkbenchError(507, "workspace_disk_full", "工作区空间不足。请释放空间后继续此工作。",
                                 free_bytes=free, required_bytes=minimum)

    def put_blob(self, data: bytes) -> str:
        try:
            return self._write_blob(data)
        except OSError as exc:
            if exc.errno in (errno.ENOSPC, errno.EDQUOT) or getattr(exc, "winerror", None) in (39, 112):
                raise WorkbenchError(507, "workspace_disk_full", "工作区空间不足。请释放空间后继续此工作。") from None
            raise

    def _write_blob(self, data: bytes) -> str:
        digest = sha(data)
        path = self.blob_path(digest)
        if path.exists():
            self.read_blob(digest)
            return digest
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".incoming-", delete=False) as output:
            staged = Path(output.name)
            try:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            except BaseException:
                output.close()
                staged.unlink(missing_ok=True)
                raise
        try:
            # Concurrent staging of identical bytes is harmless, but avoid replacing
            # a media file an active client may already be reading.
            if not path.exists():
                try:
                    os.replace(staged, path)
                except PermissionError:
                    if not path.exists():
                        raise
            self.read_blob(digest)
        finally:
            staged.unlink(missing_ok=True)
        return digest

    def previous_command(self, db, scope: str, key: str, payload):
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{8,128}", key):
            raise WorkbenchError(400, "invalid_command_key", "缺少有效的提交标识。")
        fingerprint = sha(serialize(payload).encode("utf-8"))
        saved = db.execute("SELECT hash, result FROM commands WHERE scope=? AND key=?", (scope, key)).fetchone()
        if saved is None:
            return fingerprint, None
        if saved["hash"] != fingerprint:
            raise WorkbenchError(409, "command_changed", "这次提交的内容已变更。请检查后重新提交。")
        return fingerprint, json.loads(saved["result"])

    def command(self, scope: str, key: str, payload, apply):
        with self.transaction(write=True) as db:
            fingerprint, saved = self.previous_command(db, scope, key, payload)
            if saved is not None:
                return saved
            result = apply(db)
            db.execute(
                "INSERT INTO commands (scope,key,hash,result) VALUES (?,?,?,?)",
                (scope, key, fingerprint, serialize(result)),
            )
            return result


def event(db, project: str, kind: str, entity: str, **payload):
    db.execute(
        "INSERT INTO events (project_id,kind,entity_id,payload,created_at) VALUES (?,?,?,?,?)",
        (project, kind, entity, serialize(payload), timestamp()),
    )
