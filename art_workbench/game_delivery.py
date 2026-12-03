"""Plan and apply fixed deliveries to a project's explicitly linked game folder."""
from io import BytesIO
import base64
import ntpath
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from .errors import WorkbenchError
from .service import project_for, thumbnail
from .workspace import event, new_id, serialize, sha, timestamp

MAX_WRITE_BYTES = 256 * 1024 * 1024


def relative_path(value):
    if not isinstance(value, str) or not value or len(value) > 350 or re.search(r'[\\:<>"|?*\x00-\x1f]', value):
        raise WorkbenchError(422, "game_export_path", "请选择工程下的相对目录。")
    parts = value.split('/')
    reserved = getattr(ntpath,'isreserved',None)
    if any(part in ('', '.', '..') or part.endswith((' ', '.')) or
           (reserved(part) if reserved else PureWindowsPath(part).is_reserved()) for part in parts):
        raise WorkbenchError(422, "game_export_path", "交付路径含无效的文件或目录名称。")
    return PurePosixPath(value)


def destination(root, name):
    path = root.joinpath(*relative_path(name).parts)
    if path.resolve() != path or not path.resolve().is_relative_to(root):
        raise WorkbenchError(409, "game_export_link", "交付目录含符号链接或目录重定向，请换到工程内的普通目录。")
    return path


def content(path):
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > MAX_WRITE_BYTES:
        raise WorkbenchError(409, "game_export_file_unavailable", "目标位置已有目录或过大的文件，请先确认目标路径。", path=str(path))
    return path.read_bytes()


def collect(service, db, project, body):
    project_for(db, project)
    linked = db.execute("SELECT game_root FROM project_locations WHERE project_id=?", (project,)).fetchone()
    if not linked or not linked[0] or not (root := Path(linked[0])).is_dir():
        raise WorkbenchError(409, "game_root_required", "请在项目概况里关联要交付的游戏工程。")
    if root.resolve() != root or root == service.workspace.root or root.is_relative_to(service.workspace.root):
        raise WorkbenchError(409, "game_root_required", "请关联工作台数据目录以外的游戏工程。")
    folder = relative_path(body.get("folder", "art/workbench"))
    ids = body.get("delivery_ids")
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 12 or
            any(not isinstance(v, str) or not re.fullmatch(r"delivery_[a-f0-9]{32}", v) for v in ids) or len(ids) != len(set(ids))):
        raise WorkbenchError(422, "game_export_selection", "请选择 1 至 12 份固定交付。")
    assets = set()
    parts = []
    files = {}
    total = 0
    for identifier in ids:
        row = db.execute("""SELECT d.blob,d.version_id,v.asset_id,a.name FROM deliveries d
              JOIN versions v ON d.version_id=v.id JOIN assets a ON a.id=v.asset_id WHERE d.id=? AND d.project_id=?""",
                         (identifier, project)).fetchone()
        if not row:
            raise WorkbenchError(404, "delivery_not_found", "所选交付不在当前项目内。")
        if row["asset_id"] in assets:
            raise WorkbenchError(422, "duplicate_game_asset", "成套交付中每件作品选一个版本。")
        assets.add(row["asset_id"])
        part = {"delivery_id": identifier, "version_id": row["version_id"], "asset_id": row["asset_id"], "name": row["name"]}
        parts.append(part)
        with ZipFile(BytesIO(service.workspace.read_blob(row["blob"]))) as archive:
            for entry in archive.infolist():
                if entry.is_dir() or not (entry.filename == 'manifest.json' or entry.filename.startswith('asset/')):
                    continue
                total += entry.file_size
                if total > MAX_WRITE_BYTES or len(files) >= 4096:
                    raise WorkbenchError(413, "game_export_too_large", "成套交付超过本机一次写入的 256 MiB 或 4096 个文件。")
                sub = relative_path(entry.filename)
                name = str(folder / row["asset_id"] / sub)
                # An older generic ZIP can contain an identical duplicate output name.
                raw = archive.read(entry)
                if name in files and files[name][0] != raw:
                    raise WorkbenchError(409, "delivery_path_conflict", "固定交付内同名文件内容不同。请从原作品重新导出。")
                files[name] = (raw, identifier)
    names = {name.casefold() for name in files}
    if len(names) != len(files) or any(str(parent) in names for name in names for parent in PurePosixPath(name).parents):
        raise WorkbenchError(409, "delivery_path_conflict", "文件名在当前系统会重叠，请核对固定交付。")
    return root, parts, files


def plan(service, db, project, body):
    root, parts, files = collect(service, db, project, body)
    previous = {row['path']: row['digest'] for row in db.execute(
                  "SELECT path,digest FROM game_delivery_files WHERE project_id=? AND root=?", (project, str(root)))}
    items = []
    previous_bytes = 0
    for name, (raw, identifier) in files.items():
        before = content(destination(root, name))
        current = sha(before) if before is not None else None
        digest = sha(raw)
        if before is not None and current != digest:
            previous_bytes += len(before)
        if previous_bytes > MAX_WRITE_BYTES:
            raise WorkbenchError(413, "game_export_too_large", "目标目录的待替换文件超过 256 MiB，请分批交付。")
        state = ('same' if current == digest else 'add' if current is None else
                 'replace' if current == previous.get(name) else 'conflict')
        items.append({"path":name,"state":state,"current_sha256":current,"new_sha256":digest,
                      "bytes":len(raw),"delivery_id": identifier})
    result = {"root":str(root),"parts":parts,"files":items}
    return {**result,"preview_hash":sha(serialize(result).encode('utf-8'))}, files


def preview(service, project, body):
    with service.workspace.transaction() as db:
        result, _ = plan(service, db, project, body)
    return result


def compare(service, project, body):
    with service.workspace.transaction() as db:
        result, files = plan(service, db, project, body)
    name = body.get('path')
    if not isinstance(name,str) or name not in files or result['preview_hash'] != body.get('preview_hash'):
        raise WorkbenchError(409, 'game_export_changed', '目标文件或交付已变化。请刷新预检。')
    current = content(destination(Path(result['root']),name))
    observed = next(item['current_sha256'] for item in result['files'] if item['path'] == name)
    if (sha(current) if current is not None else None) != observed:
        raise WorkbenchError(409, 'game_export_changed', '工程文件已变化。请刷新预检。')
    incoming = files[name][0]
    def picture(raw):
        if raw is None or not raw.startswith(b'\x89PNG\r\n\x1a\n'):
            return None
        try:
            return 'data:image/png;base64,' + base64.b64encode(thumbnail(raw,160)).decode('ascii')
        except (ValueError, OSError, WorkbenchError):
            return None
    return {'current':picture(current),'incoming':picture(incoming),'current_bytes':len(current) if current is not None else None,
            'incoming_bytes':len(incoming),'path':name}


def write_atomic(path, raw, create):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(prefix='.art-platform-', dir=path.parent, delete=False) as output:
        staged = Path(output.name)
        output.write(raw)
        output.flush()
        os.fsync(output.fileno())
    try:
        if create and os.name == 'nt':
            os.rename(staged, path)
        elif create:
            os.link(staged, path)
        else:
            os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def apply_delivery(service, key, project, body):
    choices = body.get('choices', {})
    if not isinstance(choices, dict) or any(value not in ('keep', 'replace') for value in choices.values()):
        raise WorkbenchError(422, 'game_export_choices', '请逐项决定保留还是替换。')

    def apply(db):
        result, files = plan(service, db, project, body)
        if result['preview_hash'] != body.get('preview_hash'):
            raise WorkbenchError(409, 'game_export_changed', '目标文件或交付已变化。请刷新预检。')
        conflicts = {item['path'] for item in result['files'] if item['state'] == 'conflict'}
        if set(choices) != conflicts:
            raise WorkbenchError(422, 'game_export_choices', '每个有冲突的文件都要选择保留或替换。')
        root = Path(result['root'])
        written = []
        now = timestamp()
        try:
            for item in result['files']:
                name = item['path']
                if choices.get(name) == 'keep':
                    continue
                path = destination(root, name)
                before = content(path)
                digest = sha(before) if before is not None else None
                if digest != item['current_sha256']:
                    raise WorkbenchError(409, 'game_export_changed', '写入前发现目标文件有变化，请重新预检。')
                if item['state'] != 'same':
                    write_atomic(path, files[name][0], before is None)
                    written.append((path,before,item['new_sha256']))
                db.execute("INSERT OR REPLACE INTO game_delivery_files VALUES(?,?,?,?,?,?)",
                           (project, str(root), name, item['new_sha256'], item['delivery_id'], now))
        except Exception as error:
            recovery = []
            for path,before,expected in reversed(written):
                try:
                    current = content(path)
                    if current is None or sha(current)!=expected:
                        recovery.append(str(path.relative_to(root)))
                    elif before is None:
                        path.unlink()
                    else:
                        write_atomic(path,before,False)
                except (OSError, WorkbenchError):
                    recovery.append(str(path.relative_to(root)))
            if recovery:
                raise WorkbenchError(409, 'game_export_recovery_required', '游戏目录在写入时发生变化。请核对这些实际文件。',
                                     paths=recovery) from error
            if isinstance(error, WorkbenchError):
                raise
            if isinstance(error, OSError):
                raise WorkbenchError(422, 'game_export_write_failed', '无法写入游戏目录。请检查文件是否被占用和目录权限。') from error
            raise
        identifier = new_id('deployment')
        status = {**result, 'choices': choices, 'written':len(written)}
        db.execute('INSERT INTO game_deployments VALUES(?,?,?,?)', (identifier,project,serialize(status),now))
        event(db,project,'delivery.installed',identifier,written=len(written))
        return {'id':identifier,**status}
    with service.workspace.media_guard:
        return service.workspace.command(f'{project}.game-export', key, body, apply)
