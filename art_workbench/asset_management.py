"""CAS metadata and recoverable trash without breaking published references."""
import json

from .errors import WorkbenchError
from .service import label
from .workspace import event, serialize, timestamp


def update_asset(service, key, identifier, body, *, trash=False):
    ws = service.workspace
    def apply(db):
        asset = db.execute("SELECT * FROM assets WHERE id=?", (identifier,)).fetchone()
        if not asset:
            raise WorkbenchError(404, "asset_not_found", "没有找到这份作品。")
        before = db.execute("SELECT * FROM asset_metadata WHERE asset_id=?", (identifier,)).fetchone()
        rev = before["rev"] if before else 0
        if type(body.get("expected_rev")) is not int or body["expected_rev"] != rev:
            raise WorkbenchError(409, "asset_changed", "作品信息已被更新，请重新读取后再操作。", current_rev=rev)
        tags = json.loads(before["tags"]) if before else []
        trashed_at = before["trashed_at"] if before else None
        name = asset["name"]
        if trash:
            if type(body.get("trashed")) is not bool:
                raise WorkbenchError(422, "invalid_trash", "请明确移到回收站或恢复。")
            if body["trashed"]:
                protects = []
                if db.execute("SELECT 1 FROM adoption WHERE asset_id=?", (identifier,)).fetchone():
                    protects.append("当前采用")
                if db.execute("""SELECT 1 FROM deliveries d JOIN versions v ON v.id=d.version_id
                               WHERE v.asset_id=? LIMIT 1""", (identifier,)).fetchone():
                    protects.append("历史交付")
                if db.execute("""SELECT 1 FROM work_orders w JOIN versions v ON v.id=w.base_version_id
                               WHERE v.asset_id=? AND w.state IN ('queued','running','waiting_approval','acceptance_unknown')
                               LIMIT 1""", (identifier,)).fetchone():
                    protects.append("未结制作")
                if db.execute(
                    "SELECT 1 FROM version_slots WHERE object_key=? LIMIT 1", (identifier,),
                ).fetchone():
                    protects.append("角色动作子项")
                checkouts = db.execute("SELECT 1 FROM sqlite_master WHERE name='lifecycle_checkouts'").fetchone()
                if checkouts and db.execute("SELECT 1 FROM lifecycle_checkouts WHERE asset_id=? AND state='open'", (identifier,)).fetchone():
                    protects.append("外部改稿签出")
                if protects:
                    raise WorkbenchError(409, "asset_referenced", "作品仍被使用，请先处理所列引用。", references=protects)
                trashed_at = timestamp()
            else:
                trashed_at = None
        else:
            name = label(body.get("name", name), "作品名称")
            tags = body.get("tags", tags)
            if not isinstance(tags, list) or len(tags) > 40:
                raise WorkbenchError(422, "invalid_tags", "作品标签最多 40 个。")
            tags = list(dict.fromkeys(label(v, "标签", 40) for v in tags))
            db.execute("UPDATE assets SET name=? WHERE id=?", (name, identifier))
        db.execute(
            """INSERT INTO asset_metadata VALUES (?,?,?,?) ON CONFLICT(asset_id) DO UPDATE SET
               rev=excluded.rev,tags=excluded.tags,trashed_at=excluded.trashed_at""",
            (identifier, rev + 1, serialize(tags), trashed_at),
        )
        event(db, asset["project_id"], "asset.trashed" if trash else "asset.renamed", identifier, rev=rev + 1)
        return {"id": identifier, "name": name, "tags": tags, "metadata_rev": rev + 1, "trashed": bool(trashed_at)}
    return ws.command(f"{identifier}." + ("trash" if trash else "metadata"), key, body, apply)
