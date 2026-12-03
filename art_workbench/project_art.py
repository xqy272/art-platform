"""Project inventory, per-version notes and handoffs for the local workbench."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil

from .errors import WorkbenchError
from .service import label, project_for, project_spec_for, text_value, version_for
from .workspace import event, new_id, serialize, timestamp

CATEGORIES = {"uncategorized": "未分类", "design": "设定", "animation": "角色动画",
              "terrain": "地图与地形", "effect": "特效", "prop": "道具", "ui": "界面"}
HOSTS = {"codex": ("Codex", "codex"), "claude": ("Claude Code", "claude")}


def setting_impacts(db, project):
    return [dict(row) for row in db.execute("""SELECT DISTINCT current.version_id AS setting_version_id,
            definition.name AS setting_name, result.id AS affected_version_id,
            asset.id AS asset_id, asset.name AS asset_name, review.decision
        FROM asset_classifications c
        JOIN assets definition ON definition.id=c.asset_id AND definition.project_id=?
        JOIN adoption current ON current.asset_id=definition.id AND current.slot='default'
        JOIN versions old ON old.asset_id=definition.id AND old.id!=current.version_id
        JOIN work_orders w ON w.project_id=definition.project_id AND (w.base_version_id=old.id OR EXISTS (
            SELECT 1 FROM json_each(w.refs) ref WHERE json_extract(ref.value,'$.version_id')=old.id))
        JOIN versions result ON result.work_id=w.id AND result.asset_id!=definition.id
        JOIN assets asset ON asset.id=result.asset_id
        LEFT JOIN asset_metadata m ON m.asset_id=asset.id
        LEFT JOIN character_setting_reviews review ON review.setting_version_id=current.version_id AND review.affected_version_id=result.id
        WHERE c.category='design' AND m.trashed_at IS NULL ORDER BY definition.name,asset.name,result.id""", (project,))]


def record_setting_review(service, key, project, body):
    setting, affected, decision = (body.get(name) for name in ('setting_version_id','affected_version_id','decision'))
    if decision not in ('keep','check'):
        raise WorkbenchError(422,'setting_review_decision','请选择沿用或加入待检查。')

    def apply(db):
        project_for(db,project)
        if not any(item['setting_version_id']==setting and item['affected_version_id']==affected for item in setting_impacts(db,project)):
            raise WorkbenchError(409,'setting_review_changed','角色设定已变化，请按当前设定重新核对。')
        db.execute("""INSERT INTO character_setting_reviews VALUES(?,?,?,?,?,?)
                   ON CONFLICT(setting_version_id,affected_version_id) DO UPDATE SET decision=excluded.decision,updated_at=excluded.updated_at""",
                   (new_id('settingreview'),project,setting,affected,decision,timestamp()))
        event(db,project,'setting.impact_reviewed',affected,setting=setting,decision=decision)
        return {'setting_version_id':setting,'affected_version_id':affected,'decision':decision}
    return service.workspace.command(f'{project}.setting-impact',key,body,apply)


def category(value):
    if not isinstance(value, str) or value not in CATEGORIES:
        raise WorkbenchError(422, "invalid_category", "请选择素材类别。")
    return value


def character_for(db, project, character):
    if character is not None and not db.execute(
        "SELECT 1 FROM project_characters WHERE id=? AND project_id=?", (character, project)
    ).fetchone():
        raise WorkbenchError(404, "character_not_found", "这个角色不在当前项目中。")
    return character


def host_options():
    return [{"id": key, "name": name, "installed": bool(shutil.which(executable))}
            for key, (name, executable) in HOSTS.items()]


def integration_status(service):
    active = {item['id'] for item in service.projects() if not item.get('archived')}
    with service.workspace.transaction() as db:
        bindings = [dict(row) for row in db.execute("""SELECT p.id,p.title,l.host,w.state,w.updated_at
            FROM project_locations l JOIN projects p ON p.id=l.project_id
            LEFT JOIN work_orders w ON w.id=(SELECT h.work_id FROM art_handoffs h
                WHERE h.project_id=p.id AND h.work_id IS NOT NULL ORDER BY h.created_at DESC,h.id DESC LIMIT 1)
            WHERE l.host IS NOT NULL ORDER BY p.title""") if row['id'] in active]
    return {'hosts':host_options(),'bindings':bindings}


def rename_project(service, key, project, body):
    title = label(body.get('title'),'项目名称',80)

    def apply(db):
        current = project_for(db,project)
        if body.get('expected_title') != current['title']:
            raise WorkbenchError(409,'project_title_changed','项目名称已更新，请刷新后再改名。')
        db.execute('UPDATE projects SET title=? WHERE id=?',(title,project))
        event(db,project,'project.renamed',project,title=title)
        return {'id':project,'title':title}
    return service.workspace.command(f'{project}.rename',key,body,apply)


def project_art(service, project):
    with service.workspace.transaction() as db:
        project_for(db, project)
        specs = project_spec_for(db, project)
        settings = db.execute("SELECT * FROM project_art_settings WHERE project_id=?", (project,)).fetchone()
        settings = dict(settings) if settings else {"fps": 12, "export_note": "", "preferred_methods": "[]"}
        settings["preferred_methods"] = json.loads(settings["preferred_methods"])
        location = db.execute("SELECT game_root,host FROM project_locations WHERE project_id=?", (project,)).fetchone()
        characters = [dict(row) for row in db.execute(
            "SELECT * FROM project_characters WHERE project_id=? ORDER BY created_at,id", (project,))]
        items = [dict(row) for row in db.execute("""SELECT m.*,a.name AS asset_name,d.version_id AS adopted_version_id,
              (SELECT v.id FROM versions v WHERE v.asset_id=m.asset_id AND v.id IS NOT d.version_id
               AND (d.version_id IS NULL OR v.created_at > (SELECT created_at FROM versions WHERE id=d.version_id))
               ORDER BY v.created_at DESC,v.rowid DESC LIMIT 1) AS candidate_version_id,
              (SELECT e.version_id FROM deliveries e JOIN versions ve ON ve.id=e.version_id WHERE ve.asset_id=m.asset_id
               ORDER BY e.created_at DESC,e.rowid DESC LIMIT 1) AS exported_version_id
              FROM project_materials m LEFT JOIN assets a ON a.id=m.asset_id
              LEFT JOIN adoption d ON d.asset_id=m.asset_id AND d.slot='default'
              WHERE m.project_id=? ORDER BY m.created_at,m.id""", (project,))]
        classifications = {row["asset_id"]: dict(row) for row in db.execute("""SELECT c.* FROM asset_classifications c
              JOIN assets a ON a.id=c.asset_id WHERE a.project_id=?""", (project,))}
        batches = [dict(row) for row in db.execute("""SELECT b.id,b.created_at,COUNT(i.version_id) AS count
              FROM import_batches b JOIN import_batch_items i ON i.batch_id=b.id
              WHERE b.project_id=? GROUP BY b.id ORDER BY b.created_at DESC,b.rowid DESC""", (project,))]
        for batch in batches:
            batch["items"] = [{**dict(row), "paths": json.loads(row["paths"])} for row in db.execute(
                "SELECT asset_id,version_id,paths FROM import_batch_items WHERE batch_id=? ORDER BY rowid", (batch["id"],))]
        impacts = setting_impacts(db, project)
    return {"spec": specs, "settings": settings, "location": dict(location) if location else {"game_root": None, "host": None},
            "hosts": host_options(), "characters": characters, "items": items,
            "categories": CATEGORIES, "classifications": classifications, "batches": batches, "setting_impacts": impacts}


def save_settings(service, key, project, body):
    fps = body.get("fps")
    if type(fps) is not int or not 1 <= fps <= 60:
        raise WorkbenchError(422, "invalid_fps", "项目帧率应为 1 到 60 的整数。")
    export_note = body.get("export_note", "")
    if export_note != "":
        export_note = text_value(export_note, "导出约定", 2000)
    methods = body.get("preferred_methods", [])
    available = {item["id"] for item in service.methods()}
    if not isinstance(methods, list) or len(methods) > 12 or any(not isinstance(m, str) or m not in available for m in methods):
        raise WorkbenchError(422, "invalid_project_methods", "请选择管线库中的常用工作流。")
    methods = list(dict.fromkeys(methods))

    def apply(db):
        project_for(db, project)
        db.execute("INSERT OR REPLACE INTO project_art_settings VALUES(?,?,?,?)", (project, fps, export_note, serialize(methods)))
        event(db, project, "project.art_settings", project)
        return {"fps": fps, "export_note": export_note, "preferred_methods": methods}
    return service.workspace.command(f"{project}.art-settings", key, body, apply)


def save_location(service, key, project, body):
    game_root = body.get("game_root")
    host = body.get("host")
    if host is not None and (not isinstance(host, str) or host not in HOSTS):
        raise WorkbenchError(422, "unknown_host", "请选择一个外部宿主。")
    if game_root:
        if not isinstance(game_root, str) or len(game_root) > 1000 or "\x00" in game_root:
            raise WorkbenchError(422, "invalid_game_root", "请输入游戏工程的绝对目录。")
        path = Path(game_root).expanduser()
        if not path.is_absolute() or not path.is_dir():
            raise WorkbenchError(422, "invalid_game_root", "请输入已存在的游戏工程绝对目录。")
        game_root = str(path.resolve())
    else:
        game_root = None

    def apply(db):
        project_for(db, project)
        db.execute("INSERT OR REPLACE INTO project_locations VALUES(?,?,?)", (project, game_root, host))
        event(db, project, "project.location", project)
        return {"game_root": game_root, "host": host}
    return service.workspace.command(f"{project}.location", key, body, apply)


def projects_at(service, game_root):
    path = Path(game_root).expanduser()
    if not path.is_absolute():
        raise WorkbenchError(422, "invalid_game_root", "请提供游戏工程的绝对目录。")
    normalized = os.path.normcase(str(path.resolve()))
    active = {project["id"] for project in service.projects() if not project.get("archived")}
    with service.workspace.transaction() as db:
        return {"projects": [dict(row) for row in db.execute("""SELECT p.id,p.title,l.host,l.game_root FROM projects p
               JOIN project_locations l ON l.project_id=p.id WHERE l.game_root IS NOT NULL""")
               if row["id"] in active and os.path.normcase(row["game_root"]) == normalized]}


def add_character(service, key, project, body):
    name = label(body.get("name"), "角色名称", 80)

    def apply(db):
        project_for(db, project)
        identifier, now = new_id("character"), timestamp()
        db.execute("INSERT INTO project_characters VALUES(?,?,?,?)", (identifier, project, name, now))
        event(db, project, "character.created", identifier)
        return {"id": identifier, "name": name}
    return service.workspace.command(f"{project}.character", key, body, apply)


def save_material(service, key, project, body, material_id=None):
    def apply(db):
        project_for(db, project)
        before = {}
        if material_id:
            row = db.execute("SELECT * FROM project_materials WHERE id=? AND project_id=?", (material_id, project)).fetchone()
            if row is None:
                raise WorkbenchError(404, "material_not_found", "没有找到这个素材清单项。")
            before = dict(row)
        title = label(body.get("title", before.get("title")), "素材名称", 100)
        kind = category(body.get("category", before.get("category", "uncategorized")))
        character = character_for(db, project, body.get("character_id", before.get("character_id")))
        asset = body.get("asset_id", before.get("asset_id"))
        used = body.get("in_game_version_id", before.get("in_game_version_id") if asset == before.get("asset_id") else None)
        if asset and not db.execute("SELECT 1 FROM assets WHERE id=? AND project_id=?", (asset, project)).fetchone():
            raise WorkbenchError(404, "asset_not_found", "作品不在当前项目。")
        if used and version_for(db, used, project)["asset_id"] != asset:
            raise WorkbenchError(422, "version_asset_mismatch", "游戏在用版必须属于关联的作品。")
        identifier = material_id or new_id("material")
        db.execute("INSERT OR REPLACE INTO project_materials VALUES(?,?,?,?,?,?,?,?)",
                   (identifier, project, title, kind, character, asset, used, before.get("created_at", timestamp())))
        event(db, project, "material.saved", identifier)
        return {"id": identifier, "asset_id": asset, "in_game_version_id": used}
    return service.workspace.command(f"{project}.material.{material_id or 'create'}", key, body, apply)


def version_annotations(service, version_id):
    with service.workspace.transaction() as db:
        version_for(db, version_id)
        return {"annotations": [{**dict(row), "location": json.loads(row["location"])} for row in db.execute(
            "SELECT * FROM version_annotations WHERE version_id=? ORDER BY created_at,rowid", (version_id,))]}


def annotation_location(db, version, location):
    if isinstance(location, dict):
        kind = location.get("kind")
        if kind == "version":
            return {"kind": kind}
        if kind == "region":
            x, y, width, height = (location.get(k) for k in ("x", "y", "width", "height"))
            if all(type(n) is int for n in (x, y, width, height)) and x >= 0 and y >= 0 and width > 0 and height > 0 \
                    and x + width <= version["width"] and y + height <= version["height"]:
                return {"kind": kind, "x": x, "y": y, "width": width, "height": height}
        if kind == "frames":
            row = db.execute("SELECT detail FROM version_metadata WHERE version_id=?", (version["id"],)).fetchone()
            manifest = json.loads(row[0]) if row else {}
            clip_id = location.get("clip_id")
            clip = next((item for item in manifest.get("clips", []) if item.get("id") == clip_id), {}) if clip_id else manifest
            first, last = location.get("first"), location.get("last")
            if type(first) is int and type(last) is int and 1 <= first <= last <= len(clip.get("frames", [])):
                return {"kind": kind, "clip_id": clip_id, "first": first, "last": last}
    raise WorkbenchError(422, "invalid_annotation_location", "请选择这版里的有效画面或帧段。")


def add_annotation(service, key, version_id, body):
    note = text_value(body.get("note"), "批注", 4000)

    def apply(db):
        version = version_for(db, version_id)
        project = db.execute("SELECT project_id FROM assets WHERE id=?", (version["asset_id"],)).fetchone()[0]
        location = annotation_location(db, version, body.get("location"))
        identifier, now = new_id("annotation"), timestamp()
        db.execute("INSERT INTO version_annotations VALUES(?,?,?,?,?)", (identifier, version_id, note, serialize(location), now))
        event(db, project, "version.annotated", version_id, annotation_id=identifier)
        return {"id": identifier, "version_id": version_id, "note": note, "location": location, "created_at": now}
    return service.workspace.command(f"{version_id}.annotate", key, body, apply)


def prepare_handoff(service, key, project, body):
    version_id = body.get("version_id")
    method = body.get("method")
    goal = text_value(body.get("goal"), "处理要求", 4000).strip()
    ids = body.get("annotation_ids", [])
    if not isinstance(ids, list) or len(ids) > 30 or any(not isinstance(identifier, str) for identifier in ids):
        raise WorkbenchError(422, "invalid_annotation_ids", "请选择该版的批注。")
    if not isinstance(method, str) or method not in {m["id"] for m in service.methods()}:
        raise WorkbenchError(422, "method_unavailable", "请选择管线库里的处理方法。")
    from .method_packs import MethodPacks
    method_pack = MethodPacks(service).selected(project, method)

    def apply(db):
        item = project_for(db, project)
        version = version_for(db, version_id, project)
        asset = db.execute("SELECT name FROM assets WHERE id=?", (version["asset_id"],)).fetchone()
        host = db.execute("SELECT host FROM project_locations WHERE project_id=?", (project,)).fetchone()
        notes = []
        for identifier in dict.fromkeys(ids):
            row = db.execute("SELECT * FROM version_annotations WHERE id=? AND version_id=?", (identifier, version_id)).fetchone()
            if row is None:
                raise WorkbenchError(422, "annotation_version_mismatch", "交接只能选用该输入版本的批注。")
            notes.append({"id": row["id"], "note": row["note"], "location": json.loads(row["location"])})
        detail = {"project_title": item["title"], "asset_id": version["asset_id"], "asset_name": asset["name"],
                  "goal": goal, "method": method, "method_pack": method_pack, "annotations": notes,
                  "spec": project_spec_for(db, project), "host": host["host"] if host else None}
        identifier, now = new_id("handoff"), timestamp()
        db.execute("INSERT INTO art_handoffs VALUES(?,?,?,NULL,?,?)", (identifier, project, version_id, serialize(detail), now))
        event(db, project, "handoff.prepared", identifier, version_id=version_id)
        return {"id": identifier, "project_id": project, "version_id": version_id, **detail}
    return service.workspace.command(f"{project}.prepare-handoff", key, body, apply)


def handoff_for(db, identifier):
    row = db.execute("SELECT * FROM art_handoffs WHERE id=?", (identifier,)).fetchone()
    if row is None:
        raise WorkbenchError(404, "handoff_not_found", "没有找到该份工作说明。")
    detail = json.loads(row["detail"])
    current = db.execute("SELECT version_id FROM adoption WHERE asset_id=? AND slot='default'", (detail["asset_id"],)).fetchone()
    return {**{key: row[key] for key in row.keys() if key != "detail"}, **detail,
            "current_adopted_version": current[0] if current else None}


def submit_handoff(service, identifier, params, transport, refs=None):
    from .production import Production
    from .media import CROP_METHOD
    with service.workspace.transaction() as db:
        handoff = handoff_for(db, identifier)
    if not isinstance(params, dict):
        raise WorkbenchError(422, "invalid_parameters", "请提供该工序的参数。")
    notes = [note["location"] for note in handoff["annotations"] if note["location"]["kind"] == "frames"]
    if handoff["method"] == "local.refine@1" and notes:
        location = notes[0]
        scope = {"kind": "clip" if location["clip_id"] else "frames", "first": location["first"], "last": location["last"]}
        if location["clip_id"]:
            scope["clip_id"] = location["clip_id"]
        if any(item != location for item in notes) or params.get("scope") != scope:
            raise WorkbenchError(409, "handoff_scope_changed", "提交范围须与批注中的帧段一致。不同帧段可分别提交。")
    if handoff["method"] == CROP_METHOD:
        raise WorkbenchError(422, "handoff_method_requires_manual_submit", "静态裁切可从查看器或 CLI 直接执行。")
    return Production(service).submit("handoff:" + identifier, handoff["project_id"], handoff["method"], handoff["version_id"],
                                      params, refs, title=" ".join(handoff["goal"].split())[:80],
                                      handoff_link={"id": identifier, "transport": transport})


def prepare_action(service, key, project, body):
    from .action_sheet import prepare_prompt
    from .production import Production
    goal = text_value(body.get("goal"), "动作描述", 2000).strip()
    with service.workspace.transaction() as db:
        project_for(db, project)
        spec = project_spec_for(db, project)
        config = db.execute("SELECT fps FROM project_art_settings WHERE project_id=?", (project,)).fetchone()
    return Production(service).submit(key, project, "provider.generate@1", None, {
        "prompt": prepare_prompt(goal, spec["text"]), "size": "1536x1024", "quality": "low", "background": "opaque",
        "action_sheet": {"fps": config[0] if config else 12, "description": goal, "style_revision": spec["rev"]},
    }, title=" ".join(goal.split())[:60])


def open_sample(service):
    from io import BytesIO
    from zipfile import ZipFile, ZipInfo
    from PIL import Image
    from .batch_intake import import_batch
    from .pipeline_common import png
    from .production_demos import hero, moss_atlas, moss_sample_scene, signal_prop

    project = service.create_project("bundled-moss-sample-project", "Moss Signal · 拆帧练习", "experiment")
    project_id = project["id"]
    frames = [hero("run", index, "east", pixel=True) for index in range(4)]
    sheet = Image.new("RGBA", (32 * 4, 32))
    for index, raw in enumerate(frames):
        with Image.open(BytesIO(raw)) as frame:
            sheet.paste(frame, (32 * index, 0))
    original = service.import_png(project_id, "bundled-moss-sample-sheet", "Moss Signal · 走路精灵表.png", png(sheet))
    sources = [
        ("苔沼 · 地形图集", "terrain", {"mode": "image"}, [moss_atlas()]),
        ("苔沼信标 · 场景示意", "terrain", {"mode": "image"}, [png(moss_sample_scene())]),
        ("信标提灯", "prop", {"mode": "image"}, [signal_prop(True)]),
        ("Moss Signal · 行走", "animation", {"mode": "sequence", "fps": 10, "asset_id": original["asset_id"]}, frames),
    ]
    batch, index = BytesIO(), 0
    with ZipFile(batch, 'w') as archive:
        groups = []
        for title, kind, options, files in sources:
            paths = []
            for number, raw in enumerate(files, 1):
                key = str(index)
                archive.writestr(ZipInfo("input/" + key), raw)
                paths.append({"key": key, "path": f"{title}/{number:02}.png"})
                index += 1
            groups.append({"title": title, "category": kind, "files": paths, **options})
        archive.writestr(ZipInfo("batch.json"), serialize({"groups": groups}))
    result = import_batch(service, project_id, "bundled-moss-sample-media-v1", batch.getvalue())
    return {"project_id": project_id, "asset_id": original["asset_id"], "version_id": original["version"]["id"],
            "animation_version_id": result["items"][-1]["version"]["id"]}
