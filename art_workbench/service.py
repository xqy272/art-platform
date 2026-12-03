"""The one local art service shared by browser and CLI."""
from __future__ import annotations

from io import BytesIO
import json
import logging
from functools import wraps
from functools import lru_cache
from threading import Event, Thread
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .errors import WorkbenchError
from .media import CROP_METHOD, crop_png, crop_rect, open_png
from .workspace import Workspace, event, new_id, serialize, sha, timestamp

log = logging.getLogger(__name__)


@lru_cache(maxsize=160)
def thumbnail(data, limit):
    with open_png(data) as image, BytesIO() as output:
        image = image.convert("RGBA")
        image.thumbnail((limit, limit))
        image.save(output, format="PNG")
        return output.getvalue()


def media_publication(fn):
    @wraps(fn)
    def guarded(self, *args, **kwargs):
        with self.workspace.media_guard:
            return fn(self, *args, **kwargs)
    return guarded


def label(value, name, limit=120):
    if not isinstance(value, str) or not (value := value.strip()) or len(value) > limit or any(
        ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value
    ):
        raise WorkbenchError(422, "invalid_label", f"{name}不能为空，且最多 {limit} 个字符。")
    return value


def text_value(value, name, limit=24000):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any((ord(c) < 32 and c not in "\n\r\t") or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise WorkbenchError(422, "invalid_text", f"{name}不能为空，且最多 {limit} 个字符。")
    return value


def project_for(db, project_id):
    row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if row is None:
        raise WorkbenchError(404, "project_not_found", "没有找到该美术项目。")
    meta = db.execute("SELECT kind FROM project_metadata WHERE project_id=?", (project_id,)).fetchone()
    return {**dict(row), "kind": meta[0] if meta else "art"}


def project_spec_for(db, project_id):
    row = db.execute("SELECT rev,text FROM project_specs WHERE project_id=? ORDER BY rev DESC LIMIT 1",
                     (project_id,)).fetchone()
    return dict(row) if row else {"rev": 0, "text": ""}


def version_for(db, version_id, project_id=None):
    row = db.execute(
        "SELECT v.*, a.project_id, a.name FROM versions v JOIN assets a ON a.id=v.asset_id WHERE v.id=?",
        (version_id,),
    ).fetchone()
    if row is None or (project_id is not None and row["project_id"] != project_id):
        raise WorkbenchError(404, "version_not_found", "该项目没有这份作品版本。")
    return row


def public_version(row):
    return {
        "id": row["id"], "asset_id": row["asset_id"], "parent_id": row["parent_id"],
        "work_id": row["work_id"], "width": row["width"], "height": row["height"],
        "sha256": row["blob"], "bytes": row["bytes"], "created_at": row["created_at"],
        "media_url": f"/api/v2/versions/{row['id']}/media",
    }


def adoption_for(db, asset_id):
    row = db.execute("SELECT version_id, rev FROM adoption WHERE asset_id=? AND slot='default'", (asset_id,)).fetchone()
    return {"asset_id": asset_id, "slot": "default",
            "version_id": row["version_id"] if row else None, "adoption_rev": row["rev"] if row else 0}


def public_work(db, row):
    result = db.execute("SELECT id FROM versions WHERE work_id=?", (row["id"],)).fetchone()
    result = {
        "id": row["id"], "project_id": row["project_id"], "base_version_id": row["base_version_id"],
        "method": row["method"], "params": json.loads(row["params"]), "state": row["state"],
        "attempt": row["attempt"], "version_id": result["id"] if result else None,
        "error": {"code": row["error_code"], "message": row["error_message"]} if row["error_code"] else None,
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }
    result.update(plan_rev=row["plan_rev"], refs=json.loads(row["refs"]), epoch=row["epoch"], origin_turn=row["origin_turn"],
                  context=json.loads(row["context_snapshot"]))
    from .naming import artifact_title, method_name
    base_name = None
    if row["base_version_id"]:
        base_name = version_for(db, row["base_version_id"], row["project_id"])["name"]
    result["title"] = result["context"].get("display", {}).get("title") or artifact_title(
        row["method"], result["params"], base_name=base_name)
    result["method_name"] = method_name(row["method"])
    if row["scope"] != "default":
        result["scope"] = json.loads(row["scope"])
    if row["connection_id"]:
        result["connection_id"] = row["connection_id"]
        result["connection_rev"] = row["connection_rev"]
    if row["state"] == "waiting_approval":
        from .production import Production
        result["proposal_hash"] = Production.proposal(row)
        connection = db.execute("SELECT config FROM connection_versions WHERE connection_id=? AND rev=?",
                                (row["connection_id"], row["connection_rev"])).fetchone()
        config = json.loads(connection[0]) if connection else {}
        result["connection"] = {k: config.get(k, "") for k in ("name", "model", "base_url")} if connection else None
    return result


def public_delivery(row):
    return {
        "id": row["id"], "version_id": row["version_id"], "sha256": row["blob"],
        "bytes": row["bytes"], "created_at": row["created_at"],
        "download_url": f"/api/v2/deliveries/{row['id']}/download",
    }


class ArtService:
    def __init__(self, workspace: Workspace):
        self.workspace = workspace

    def methods(self, project=None):
        result = [{"id": CROP_METHOD, "name": "裁切", "description": "按原图像素裁切，保留源文件。",
                   "status": "available", "input_roles": ["source"], "params_schema": {
                       "type": "object", "properties": {k: {"type": "integer"} for k in ("x","y","width","height")},
                       "required": ["x","y","width","height"],
                   }}]
        try:
            from .pipeline_media import methods
            result.extend(methods())
        except ImportError:
            pass
        from .connections import Connections
        configs = Connections(self.workspace).list()["connections"]
        image_ready = any(c["kind"] == "image" for c in configs)
        edit_ready = any(c["kind"] == "image" and c["defaults"].get("image_edit") is not False for c in configs)
        image_properties = {"prompt": {"type": "string"}, "size": {"type": "string"},
                            "quality": {"type": "string"}, "background": {"type": "string"}}
        result.extend([
            {"id": "provider.generate@1", "name": "生成图像", "description": "通过自选图像连接生成候选。",
             "available": image_ready, "reason": None if image_ready else "未配置图像连接。",
             "status": "configured_unverified" if image_ready else "connection_missing", "input_roles": [],
             "params_schema": {"type": "object", "properties": image_properties, "required": ["prompt"]}},
            {"id": "provider.edit@1", "name": "参考图编辑", "description": "明确参考与蒙版发送到编辑接口，单独验证适用范围。",
             "available": edit_ready, "reason": None if edit_ready else "没有配置允许参考编辑的图像连接。",
             "status": "configured_unverified" if edit_ready else "not_supported" if image_ready else "connection_missing", "input_roles": ["source", "mask?"],
             "params_schema": {"type": "object", "properties": {**image_properties, "hard_preserve": {"type": "boolean"}}, "required": ["prompt"]}},
        ])
        video_ready = any(c["kind"] == "video" for c in configs)
        result.append({
            "id": "provider.video@1", "name": "视频生成与原任务续取",
            "description": "沿固定连接生成片段，保留首尾参考、原任务身份和原视频，再以真实 PTS 抽帧。",
            "available": video_ready, "reason": None if video_ready else "未配置视频连接。",
            "status": "configured_unverified" if video_ready else "connection_missing",
            "input_roles": ["source?", "last_frame?"],
            "params_schema": {"type": "object", "properties": {
                "prompt": {"type": "string"}, "duration_seconds": {"type": "integer"},
                "resolution": {"type": "string"}, "fps": {"type": "number"},
            }, "required": ["prompt"]},
        })
        from .knowledge import guide, project_reviews
        from .method_examples import list_examples
        examples = list_examples()
        for method in result:
            method["experience"] = guide(method)
            method["experience"]["examples"].extend([
                {**sample, "label": sample["title"], "expectation": sample["summary"], "kind": "executable",
                 "preview_url": f"/api/v2/examples/{sample['id']}/preview"}
                for sample in examples if sample["method"] == method["id"]
            ])
        if project is not None:
            with self.workspace.transaction() as db:
                project_for(db, project)
                published = project_reviews(db, project)
            for method in result:
                if method["id"] in published:
                    method["experience"]["local_review"] = published[method["id"]]
        return result

    def projects(self, *, covers=False):
        with self.workspace.transaction() as db:
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lifecycle_projects'").fetchone()
            if covers:
                archived = "l.archived_at IS NOT NULL" if exists else "0"
                lifecycle = "LEFT JOIN lifecycle_projects l ON l.project_id=p.id" if exists else ""
                rows = db.execute(f"""SELECT p.*, COALESCE(pm.kind,'art') AS kind, {archived} AS archived,
                    (SELECT COUNT(*) FROM assets a LEFT JOIN asset_metadata m ON m.asset_id=a.id
                     WHERE a.project_id=p.id AND m.trashed_at IS NULL) AS asset_count,
                    (SELECT COALESCE(ad.version_id,(SELECT v.id FROM versions v WHERE v.asset_id=a.id
                            ORDER BY v.created_at DESC,v.rowid DESC LIMIT 1))
                     FROM assets a LEFT JOIN asset_metadata m ON m.asset_id=a.id
                     LEFT JOIN asset_classifications c ON c.asset_id=a.id
                     LEFT JOIN adoption ad ON ad.asset_id=a.id AND ad.slot='default'
                     WHERE a.project_id=p.id AND m.trashed_at IS NULL
                     ORDER BY CASE c.category WHEN 'terrain' THEN 0 WHEN 'design' THEN 1 ELSE 2 END,
                              a.created_at DESC,a.rowid DESC LIMIT 1) AS cover_id
                    FROM projects p LEFT JOIN project_metadata pm ON pm.project_id=p.id
                    {lifecycle} ORDER BY p.created_at DESC,p.id""")
                projects = []
                for row in rows:
                    project = dict(row)
                    cover = project.pop('cover_id')
                    project['archived'] = bool(project['archived'])
                    project['cover_url'] = f'/api/v2/versions/{cover}/media?preview=480' if cover else None
                    projects.append(project)
                return projects
            if exists:
                return [{**dict(row), "archived": row["archived_at"] is not None} for row in db.execute(
                    """SELECT p.*,l.archived_at FROM projects p LEFT JOIN lifecycle_projects l ON l.project_id=p.id
                       ORDER BY p.created_at DESC,p.id""",
                )]
            return [dict(row) for row in db.execute("SELECT * FROM projects ORDER BY created_at DESC, id")]

    def create_project(self, key: str, title, kind="art"):
        title = label(title, "项目名称", 80)
        if kind not in ("art", "experiment"):
            raise WorkbenchError(422, "invalid_project_kind", "请选择美术或试验项目。")

        def apply(db):
            project_id, created = new_id("project"), timestamp()
            db.execute("INSERT INTO projects VALUES (?,?,?)", (project_id, title, created))
            db.execute("INSERT INTO project_metadata VALUES (?,?)", (project_id, kind))
            event(db, project_id, "project.created", project_id)
            return {"id": project_id, "title": title, "created_at": created, "kind": kind}

        return self.workspace.command("projects.create", key,
                                      {"title": title} if kind == "art" else {"title": title, "kind": kind}, apply)

    @media_publication
    def import_png(self, project_id: str, key: str, name, data: bytes):
        name = label(name, "文件名")
        payload = {"name": name, "sha256": sha(data)}
        scope = f"{project_id}.import"
        with self.workspace.transaction() as db:
            project_for(db, project_id)
            _, replay = self.workspace.previous_command(db, scope, key, payload)
        if replay is not None:
            return replay
        with open_png(data) as image:
            width, height = image.size
        from .quality import image_report
        technical = image_report(data)
        digest = self.workspace.put_blob(data)

        def apply(db):
            asset_id, version_id, created = new_id("asset"), new_id("version"), timestamp()
            duplicate = db.execute(
                """SELECT v.asset_id FROM versions v JOIN assets a ON a.id=v.asset_id
                   WHERE a.project_id=? AND v.parent_id IS NULL AND v.blob=? ORDER BY v.created_at LIMIT 1""",
                (project_id, digest),
            ).fetchone()
            db.execute("INSERT INTO assets VALUES (?,?,?,?)", (asset_id, project_id, name, created))
            db.execute(
                """INSERT INTO versions (id,asset_id,parent_id,work_id,width,height,blob,bytes,created_at)
                   VALUES (?,?,NULL,NULL,?,?,?,?,?)""",
                (version_id, asset_id, width, height, digest, len(data), created),
            )
            db.execute("INSERT INTO version_metadata VALUES (?,?,?,?)", (
                version_id, "image", serialize({"media_kind": "image", "method": "import.png",
                    "primary_file": "source.png", "quality_report": {"image": technical, "artistic_review": "pending"}}),
                serialize({"source.png": digest}),
            ))
            event(db, project_id, "asset.imported", asset_id, version_id=version_id)
            return {"asset_id": asset_id, "version": public_version(version_for(db, version_id)),
                    "same_content_asset_id": duplicate["asset_id"] if duplicate else None}

        return self.workspace.command(scope, key, payload, apply)

    def crop(self, project_id: str, key: str, version_id: str, rect, *, origin_turn=None, refs=None, receipt_identity=None,
             plan_link=None, title=None):
        from .references import freeze_reference, reference_shape
        from .plans import bind_step, guarded_step
        from .method_packs import MethodPacks
        from .naming import title_value, artifact_title
        title = title_value(title)
        pack = MethodPacks(self).selected(project_id, CROP_METHOD)
        refs = refs or []
        shapes = [reference_shape(ref, recipe=True) for ref in refs]
        identity = refs if receipt_identity is None else receipt_identity
        with self.workspace.transaction() as db:
            base = version_for(db, version_id, project_id)
            rect = crop_rect(rect, base["width"], base["height"])

        def apply(db):
            plan = guarded_step(db, plan_link)
            frozen_refs = [freeze_reference(db, project_id, ref) for ref in shapes]
            work_id, created = new_id("work"), timestamp()
            db.execute(
                """INSERT INTO work_orders (id,project_id,base_version_id,method,params,state,created_at,updated_at,origin_turn,
                   context_snapshot,refs) VALUES (?,?,?,?,?,'queued',?,?,?,?,?)""",
                (work_id, project_id, version_id, CROP_METHOD, serialize(rect), created, created, origin_turn,
                 serialize({"spec": json.loads(plan["detail"])["spec"] if plan else project_spec_for(db, project_id),
                            "display": {"title": artifact_title(CROP_METHOD, rect, base_name=base["name"], explicit=title)},
                            "method_pack": json.loads(plan["step_detail"]).get("method_pack") if plan else pack}),
                 serialize(frozen_refs)),
            )
            event(db, project_id, "work.queued", work_id, base_version_id=version_id)
            bind_step(db, plan_link, work_id)
            return {"id": work_id, "project_id": project_id, "base_version_id": version_id, "state": "queued"}

        return self.workspace.command(
            f"{project_id}.{CROP_METHOD}", key,
            {"base_version_id": version_id, "rect": rect, **({"origin_turn": origin_turn} if origin_turn else {}),
             **({"refs": identity} if identity else {}), **({"plan": plan_link} if plan_link else {}),
             **({"title": title} if title else {})}, apply,
        )

    def work(self, work_id: str):
        with self.workspace.transaction() as db:
            row = db.execute("SELECT * FROM work_orders WHERE id=?", (work_id,)).fetchone()
            if row is None:
                raise WorkbenchError(404, "work_not_found", "没有找到该制作任务。")
            return public_work(db, row)

    def adopt(self, asset_id: str, key: str, version_id: str, expected: int):
        def apply(db):
            version = version_for(db, version_id)
            if version["asset_id"] != asset_id:
                raise WorkbenchError(404, "version_not_found", "该作品没有这个候选版本。")
            before = adoption_for(db, asset_id)
            if before["adoption_rev"] != expected:
                raise WorkbenchError(
                    412, "adoption_changed", "其他操作已经更新采用。请比较后再决定。",
                    **before, candidate_version_id=version_id,
                )
            rev = expected + 1
            db.execute(
                """INSERT INTO adoption VALUES (?,'default',?,?)
                   ON CONFLICT(asset_id,slot) DO UPDATE SET version_id=excluded.version_id, rev=excluded.rev""",
                (asset_id, version_id, rev),
            )
            db.execute(
                "INSERT INTO adoption_history VALUES (?,'default',?,?,?)",
                (asset_id, rev, version_id, timestamp()),
            )
            event(db, version["project_id"], "asset.adopted", asset_id, version_id=version_id, adoption_rev=rev)
            return {"asset_id": asset_id, "slot": "default", "version_id": version_id, "adoption_rev": rev}

        return self.workspace.command(
            f"{asset_id}.adopt.default", key, {"version_id": version_id, "expected_rev": expected}, apply,
        )

    def workbench(self, project_id: str):
        with self.workspace.transaction() as db:
            project = project_for(db, project_id)
            assets = {}
            for row in db.execute(
                """SELECT a.*,m.rev AS metadata_rev,m.tags,m.trashed_at,d.version_id AS adopted,d.rev AS adoption_rev
                   FROM assets a LEFT JOIN asset_metadata m ON m.asset_id=a.id
                   LEFT JOIN adoption d ON d.asset_id=a.id AND d.slot='default'
                   WHERE a.project_id=? ORDER BY a.created_at,a.id""", (project_id,),
            ):
                assets[row["id"]] = {
                    "id": row["id"], "project_id": row["project_id"], "name": row["name"], "created_at": row["created_at"],
                    "metadata_rev": row["metadata_rev"] or 0, "tags": json.loads(row["tags"] or "[]"),
                    "trashed": bool(row["trashed_at"]), "versions": [], "adoption": {
                        "asset_id": row["id"], "slot": "default", "version_id": row["adopted"], "adoption_rev": row["adoption_rev"] or 0,
                    },
                }
            for row in db.execute(
                """SELECT v.*,m.kind AS media_kind,m.detail,m.files,s.object_key,s.slot,g.name AS group_name,
                          w.context_snapshot AS work_context
                   FROM versions v JOIN assets a ON a.id=v.asset_id
                   LEFT JOIN work_orders w ON w.id=v.work_id
                   LEFT JOIN version_metadata m ON m.version_id=v.id LEFT JOIN version_slots s ON s.version_id=v.id
                   LEFT JOIN assets g ON g.id=s.object_key
                   WHERE a.project_id=? ORDER BY v.created_at, v.id""", (project_id,),
            ):
                version = public_version(row)
                display = json.loads(row["work_context"] or "{}").get("display", {})
                if display.get("title"):
                    version["title"] = display["title"]
                if row["media_kind"]:
                    version.update(media_kind=row["media_kind"], manifest=json.loads(row["detail"]),
                                   files=[{"name": name, "sha256": digest,
                                           "url": f"/api/v2/versions/{row['id']}/files/" + name}
                                          for name, digest in json.loads(row["files"]).items()])
                if row["slot"]:
                    assets[row["asset_id"]].update(object_key=row["object_key"], slot=row["slot"], group_name=row["group_name"])
                assets[row["asset_id"]]["versions"].append(version)
            work = [public_work(db, row) for row in db.execute(
                "SELECT * FROM work_orders WHERE project_id=? ORDER BY created_at DESC, id", (project_id,),
            )]
            deliveries = [public_delivery(row) for row in db.execute(
                "SELECT * FROM deliveries WHERE project_id=? ORDER BY created_at DESC, id", (project_id,),
            )]
            seq = db.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE project_id=?", (project_id,)).fetchone()[0]
            return {"project": project, "assets": [a for a in assets.values() if not a["trashed"]],
                    "trash": [a for a in assets.values() if a["trashed"]], "work": work, "deliveries": deliveries,
                    "cursor": {"store_epoch": self.workspace.epoch, "seq": seq}}

    def version_media(self, version_id: str, preview=0):
        with self.workspace.transaction() as db:
            row = version_for(db, version_id)
        data = self.workspace.read_blob(row["blob"])
        if preview and max(row["width"], row["height"]) > preview:
            # Limit retained bytes for the in-process thumbnail cache.
            return thumbnail(data, preview) if len(data) <= 512 * 1024 else thumbnail.__wrapped__(data, preview)
        return data

    def version_file(self, version_id, name):
        with self.workspace.transaction() as db:
            version_for(db, version_id)
            row = db.execute("SELECT files FROM version_metadata WHERE version_id=?", (version_id,)).fetchone()
            digest = json.loads(row[0]).get(name) if row else None
            if not digest:
                raise WorkbenchError(404, "version_file_missing", "这版作品没有该源文件。")
        return self.workspace.read_blob(digest if isinstance(digest, str) else digest["sha256"])

    def delivery_zip(self, delivery_id: str):
        with self.workspace.transaction() as db:
            row = db.execute("SELECT blob FROM deliveries WHERE id=?", (delivery_id,)).fetchone()
            if row is None:
                raise WorkbenchError(404, "delivery_not_found", "没有找到该交付包。")
        return self.workspace.read_blob(row["blob"])

    @media_publication
    def deliver(self, project_id: str, key: str, version_id: str):
        scope, payload = f"{project_id}.deliver", {"version_id": version_id}
        with self.workspace.transaction() as db:
            _, replay = self.workspace.previous_command(db, scope, key, payload)
            if replay is not None:
                return replay
            version = version_for(db, version_id, project_id)
            lineage = []
            current = version
            seen = set()
            while True:
                if current["id"] in seen:
                    raise WorkbenchError(409, "invalid_lineage", "作品的来源链损坏，未导出。")
                seen.add(current["id"])
                item = public_version(current)
                item.pop("media_url")
                if current["work_id"]:
                    work = db.execute("SELECT method,params FROM work_orders WHERE id=?", (current["work_id"],)).fetchone()
                    item.update(method=work["method"], params=json.loads(work["params"]))
                lineage.append(item)
                if current["parent_id"] is None:
                    break
                current = version_for(db, current["parent_id"], project_id)
            extras = db.execute("SELECT files,detail,kind FROM version_metadata WHERE version_id=?", (version_id,)).fetchone()
        files = [
            {"path": "asset/output.png", "sha256": version["blob"], "version_id": version_id},
            {"path": "source/original.png", "sha256": current["blob"], "version_id": current["id"]},
        ]
        if extras:
            for name, digest in json.loads(extras["files"]).items():
                files.append({"path": "asset/" + name, "sha256": digest, "version_id": version_id})
        manifest = {"schema_version": 1, "kind": "generic-art", "project_id": project_id,
                    "asset_id": version["asset_id"], "asset_name": version["name"], "version_id": version_id,
                    "files": files, "lineage": lineage}
        if extras:
            manifest.update(media_kind=extras["kind"], media=json.loads(extras["detail"]))
        with BytesIO() as buffer:
            with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
                archive.writestr(ZipInfo("manifest.json"), (serialize(manifest) + "\n").encode("utf-8"), ZIP_DEFLATED)
                for file in files:
                    archive.writestr(ZipInfo(file["path"]), self.workspace.read_blob(file["sha256"]), ZIP_DEFLATED)
            data = buffer.getvalue()
        digest = self.workspace.put_blob(data)

        def apply(db):
            delivery_id = new_id("delivery")
            db.execute(
                "INSERT INTO deliveries VALUES (?,?,?,?,?,?)",
                (delivery_id, project_id, version_id, digest, len(data), timestamp()),
            )
            event(db, project_id, "delivery.ready", delivery_id, version_id=version_id)
            return public_delivery(db.execute("SELECT * FROM deliveries WHERE id=?", (delivery_id,)).fetchone())

        return self.workspace.command(scope, key, payload, apply)

    def requeue_interrupted(self):
        with self.workspace.transaction(write=True) as db:
            for row in db.execute(
                "SELECT id,project_id FROM work_orders WHERE state='running' AND method=?", (CROP_METHOD,),
            ).fetchall():
                db.execute("UPDATE work_orders SET state='queued',updated_at=? WHERE id=?", (timestamp(), row["id"]))
                event(db, row["project_id"], "work.recovered", row["id"])

    def claim_crop(self):
        with self.workspace.transaction(write=True) as db:
            row = db.execute(
                """SELECT w.*,v.asset_id,v.blob FROM work_orders w JOIN versions v ON v.id=w.base_version_id
                   WHERE w.state='queued' AND w.method=? ORDER BY w.created_at, w.id LIMIT 1""", (CROP_METHOD,),
            ).fetchone()
            if row is None:
                return None
            attempt = row["attempt"] + 1
            db.execute(
                "UPDATE work_orders SET state='running',attempt=?,updated_at=? WHERE id=?",
                (attempt, timestamp(), row["id"]),
            )
            event(db, row["project_id"], "work.running", row["id"], attempt=attempt)
            return {**dict(row), "attempt": attempt}

    @media_publication
    def render_crop(self, work):
        try:
            rect = json.loads(work["params"])
            data = crop_png(self.workspace.read_blob(work["blob"]), rect)
            with open_png(data) as image:
                width, height = image.size
            digest = self.workspace.put_blob(data)
        except WorkbenchError as exc:
            self.fail(work, exc.code, str(exc))
            return
        except OSError:
            self.fail(work, "output_write_failed", "无法保存裁切结果。请检查工作区空间和写入权限。")
            return
        with self.workspace.transaction(write=True) as db:
            updated = db.execute(
                """UPDATE work_orders SET state='ready',updated_at=?
                   WHERE id=? AND state='running' AND attempt=?""",
                (timestamp(), work["id"], work["attempt"]),
            ).rowcount
            if updated:
                version_id = new_id("version")
                db.execute(
                    "INSERT INTO versions VALUES (?,?,?,?,?,?,?,?,?)",
                    (version_id, work["asset_id"], work["base_version_id"], work["id"],
                     width, height, digest, len(data), timestamp()),
                )
                event(db, work["project_id"], "asset.version_ready", work["asset_id"],
                      version_id=version_id, work_id=work["id"])

    def fail(self, work, code, message):
        with self.workspace.transaction(write=True) as db:
            updated = db.execute(
                """UPDATE work_orders SET state='failed',updated_at=?,error_code=?,error_message=?
                   WHERE id=? AND state='running' AND attempt=?""",
                (timestamp(), code, message, work["id"], work["attempt"]),
            ).rowcount
            if updated:
                event(db, work["project_id"], "work.failed", work["id"], code=code)


class LocalWorker:
    def __init__(self, service: ArtService):
        self.service = service
        self.stopping = Event()
        self.available = Event()
        self.thread = Thread(target=self.run, name="local-art-worker", daemon=True)

    def __enter__(self):
        self.service.requeue_interrupted()
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stopping.set()
        self.available.set()
        self.thread.join()

    def wake(self):
        self.available.set()

    def run(self):
        while not self.stopping.is_set():
            self.available.clear()
            try:
                work = self.service.claim_crop()
                if work:
                    try:
                        self.service.render_crop(work)
                    except Exception:
                        log.exception("Crop failed before publication")
                        self.service.fail(work, "crop_failed", "裁切未能完成。原作品和已有版本仍可使用。")
                    continue
            except Exception:
                log.exception("Local work queue unavailable")
            self.available.wait(timeout=0.5)
