"""HTTP bindings for collaboration, methods and data maintenance."""
from __future__ import annotations

import json
from mimetypes import guess_type
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, unquote, urlsplit

from .collaboration import Collaboration
from .connections import Connections
from .errors import WorkbenchError
from .production import Production
from . import project_art
from .workspace import event, new_id, serialize, timestamp

ID = r"[a-z]+_[a-f0-9]{32}"


def legacy_root(value):
    if not isinstance(value, str) or not value.strip():
        raise WorkbenchError(422, "legacy_root_required", "请填写旧工作台数据的绝对目录。")
    root = Path(value.strip()).expanduser()
    if not root.is_absolute():
        raise WorkbenchError(422, "legacy_root_required", "请填写旧工作台数据的绝对目录。")
    return root


def read(h, path):
    service, ws = h.server.service, h.server.service.workspace
    collab = Collaboration(service)
    query = parse_qs(urlsplit(h.path).query)
    result = None
    if path == "/api/v2/methods":
        result = {"methods": service.methods()}
    elif path == '/api/v2/integrations':
        result = project_art.integration_status(service)
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/art", path):
        result = project_art.project_art(service, match[1])
    elif path == "/api/v2/projects-at":
        result = project_art.projects_at(service, query.get("root", [""])[0])
    elif match := re.fullmatch(rf"/api/v2/imported-links/(project_[a-f0-9]{{32}})", path):
        keys = [value for name in ("asset", "version", "conversation", "message", "work") for value in query.get(name, [None])
                if value and re.fullmatch(ID, value)]
        with ws.transaction() as db:
            projects = db.execute("SELECT project_id FROM imported_links WHERE source_id=? ORDER BY project_id", (match[1],)).fetchall()
            matches = []
            for row in projects:
                links = {old: new for old, new in db.execute("SELECT source_id,destination_id FROM imported_links WHERE project_id=?", (row[0],))}
                if all(key in links for key in keys):
                    matches.append({"project": row[0], "objects": {key: links[key] for key in keys}})
        result = {"matches": matches}
    elif match := re.fullmatch(rf"/api/v2/versions/({ID})/annotations", path):
        result = project_art.version_annotations(service, match[1])
    elif match := re.fullmatch(rf"/api/v2/handoffs/({ID})", path):
        with ws.transaction() as db:
            result = project_art.handoff_for(db, match[1])
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/methods", path):
        result = {"methods": service.methods(match[1])}
    elif path == "/api/v2/method-packages":
        from .method_packs import MethodPacks
        project = query.get("project_id", [None])[0]
        packs = MethodPacks(service)
        if query.get("id") and query.get("version"):
            result = packs.get(project, query["id"][0], query["version"][0], query.get("phase", [None])[0])
        else:
            result = packs.search(project, query.get("q", [""])[0], phase=query.get("phase", [None])[0],
                                  method=query.get("method", [None])[0])
    elif match := re.fullmatch(rf"/api/v2/assemblies/({ID})", path):
        from .prompt_assembly import Assembly
        result = Assembly(service).inspect(match[1])
    elif match := re.fullmatch(rf"/api/v2/refinements/({ID})/preview", path):
        from .refinements import Refinements
        h.send_bytes(200, Refinements(service).media(match[1]), "image/png")
        return True
    elif path == "/api/v2/events":
        return event_stream(h, query)
    elif path == "/api/v2/examples":
        from .method_examples import list_examples
        result = {"examples": list_examples(query.get("method", [None])[0])}
    elif match := re.fullmatch(r"/api/v2/examples/([A-Za-z0-9_-]+)/preview", path):
        from .method_examples import execute_example
        variant = query.get("variant", ["normal"])[0]
        if variant not in ("normal", "revision"):
            raise WorkbenchError(422, "invalid_example", "请选择正常示例或局部返工。")
        example = execute_example(match[1], variant)
        file = example.metadata.get("preview_file", example.primary_file)
        h.send_bytes(200, example.files[file], "image/png")
        return True
    elif path == "/api/v2/connections":
        result = Connections(ws).list()
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/conversations", path):
        result = collab.conversations(match[1])
    elif match := re.fullmatch(rf"/api/v2/conversations/({ID})", path):
        result = collab.read(match[1])
    elif match := re.fullmatch(rf"/api/v2/conversations/({ID})/settings", path):
        result = collab.settings(match[1])
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/model-settings", path):
        result = collab.settings(match[1], project_level=True)
    elif match := re.fullmatch(rf"/api/v2/plans/({ID})", path):
        from .plans import Plans
        result = Plans(service).get(match[1])
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/references", path):
        result = collab.references(match[1])
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/trash", path):
        result = {"assets": service.workbench(match[1])["trash"]}
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/search", path):
        result = collab.search(match[1], query.get("q", [""])[0])
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/continuation", path):
        snapshot = service.workbench(match[1])
        result = {"snapshot": snapshot, **collab.conversations(match[1]),
                  "references": collab.references(match[1])["references"],
                  "decisions": [w for w in snapshot["work"] if w["state"] in ("waiting_approval", "acceptance_unknown", "failed", "paused")]}
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/events", path):
        after = query.get("after", ["0"])[0]
        epoch = query.get("epoch", [ws.epoch])[0]
        if epoch != ws.epoch or not after.isdecimal():
            raise WorkbenchError(409, "reset_required", "工作区或事件游标已变化，请重新读取。")
        with ws.transaction() as db:
            maximum = db.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
            if int(after) > maximum:
                raise WorkbenchError(409, "reset_required", "事件游标无法在当前工作区找到，请重新读取快照。")
            rows = db.execute("SELECT * FROM events WHERE project_id=? AND seq>? ORDER BY seq LIMIT 200", (match[1], int(after))).fetchall()
            result = {"events": [{**dict(row), "payload": json.loads(row["payload"])} for row in rows],
                      "store_epoch": ws.epoch, "seq": rows[-1]["seq"] if rows else int(after)}
    elif match := re.fullmatch(rf"/api/v2/versions/({ID})/files/(.+)", path):
        name = unquote(match[2])
        data = service.version_file(match[1], name)
        mime = guess_type(name)[0]
        if mime in ("image/png", "image/jpeg", "image/webp", "image/gif", "video/mp4", "video/webm"):
            h.send_bytes(200, data, mime)
        else:
            h.send_bytes(200, data, "application/octet-stream", Content_Disposition="attachment")
        return True
    elif match := re.fullmatch(rf"/api/v2/versions/({ID})/details", path):
        from .service import public_version, version_for
        with ws.transaction() as db:
            version = public_version(version_for(db, match[1]))
            meta = db.execute("SELECT * FROM version_metadata WHERE version_id=?", (match[1],)).fetchone()
            files = json.loads(meta["files"]) if meta else {}
        result = {"version": version, "kind": meta["kind"] if meta else "image",
                  "metadata": json.loads(meta["detail"]) if meta else {},
                  "files": [{"name": name, "sha256": digest,
                             "url": f"/api/v2/versions/{match[1]}/files/" + name,
                             "mime": guess_type(name)[0] or "application/octet-stream"}
                            for name, digest in files.items()]}
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/budget", path):
        with ws.transaction() as db:
            row = db.execute("SELECT * FROM project_limits WHERE project_id=?", (match[1],)).fetchone()
        result = dict(row) if row else {"project_id": match[1], "max_requests": None, "reserved": 0, "settled": 0}
    elif match := re.fullmatch(rf"/api/v2/work-orders/({ID})/notes", path):
        from .knowledge import notes
        result = notes(service, match[1])
    elif path == "/api/v2/maintenance":
        from .lifecycle import Lifecycle
        data = Lifecycle(service)
        result = {"space": data.space(), "cleanup": data.cleanup_preview(),
                  "pending_reconciliation": len(data.pending_reconciliation()),
                  "reconciliation_records": data.pending_reconciliation()}
    elif path == "/api/v2/legacy":
        from .legacy import LegacyImporter
        result = LegacyImporter(service, legacy_root(query.get("root", [None])[0])).preview()
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/legacy-scopes", path):
        from .legacy import LegacyArchive
        result = {"scopes": LegacyArchive.scopes(service, match[1])}
    elif match := re.fullmatch(r"/api/v2/legacy-scopes/([a-f0-9]{64})/conversations/([^/]+)", path):
        from .legacy import LegacyArchive
        result = LegacyArchive(service, match[1]).history(unquote(match[2]))
        from urllib.parse import quote
        for item in result["files"]:
            item["download_url"] = path + "/files/" + "/".join(quote(item[field], safe="") for field in ("kind","record_id","name"))
    elif match := re.fullmatch(r"/api/v2/legacy-scopes/([a-f0-9]{64})/conversations/([^/]+)/files/([^/]+)/([^/]+)/(.+)", path):
        from .legacy import LegacyArchive
        data = LegacyArchive(service, match[1]).file(*(unquote(match[i]) for i in (2,3,4,5)))
        h.send_bytes(200, data, "application/octet-stream", Content_Disposition="attachment")
        return True
    elif match := re.fullmatch(rf"/api/v2/checkouts/({ID})/download", path):
        from .lifecycle import Lifecycle
        h.send_bytes(200, Lifecycle(service).checkout_package(match[1]), "application/zip",
                     Content_Disposition=f'attachment; filename="art-source-{match[1]}.zip"')
        return True
    elif match := re.fullmatch(rf"/api/v2/manifests/({ID})/download", path):
        with ws.transaction() as db:
            row = db.execute("SELECT * FROM manifests WHERE id=?", (match[1],)).fetchone()
            if not row:
                raise WorkbenchError(404, "package_not_found", "没有找到此资料包。")
        data = ((ws.root / "cache" / (row["id"] + ".zip")).read_bytes()
                if row["kind"] in ("backup", "incoming") else ws.read_blob(row["blob"]))
        from .workspace import sha
        if sha(data) != row["blob"]:
            raise WorkbenchError(409, "package_damaged", "下载缓存校验失败。请重新创建此资料包。")
        h.send_bytes(200, data, "application/zip",
                     Content_Disposition=f'attachment; filename="art-{match[1]}.zip"')
        return True
    else:
        return False
    h.send_json(200, result)
    return True


def event_stream(h, query):
    ws = h.server.service.workspace
    project = query.get("project", [""])[0]
    epoch, after = query.get("epoch", [ws.epoch])[0], query.get("after", ["0"])[0]
    last = h.headers.get("Last-Event-ID", "")
    if last:
        epoch, separator, after = last.rpartition(":")
        if not separator:
            epoch = ""
    if epoch != ws.epoch or not after.isdecimal():
        raise WorkbenchError(409, "reset_required", "事件游标已变化，请重新读取项目快照。")
    cursor = int(after)
    from .service import project_for
    with ws.transaction() as db:
        project_for(db, project)
        maximum = db.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
    if cursor > maximum:
        raise WorkbenchError(409, "reset_required", "事件游标不能在当前工作区找到。")
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream; charset=utf-8")
    h.send_header("Cache-Control", "no-store")
    h.send_header("X-Content-Type-Options", "nosniff")
    h.end_headers()
    h.wfile.write(b"retry: 1500\n\n")
    h.wfile.flush()
    deadline, heartbeat = time.monotonic() + 45, time.monotonic()
    while time.monotonic() < deadline:
        with ws.transaction() as db:
            records = db.execute("SELECT * FROM events WHERE project_id=? AND seq>? ORDER BY seq LIMIT 100",
                                 (project, cursor)).fetchall()
        for row in records:
            data = serialize({**dict(row), "payload": json.loads(row["payload"])})
            h.wfile.write(f"id: {ws.epoch}:{row['seq']}\ndata: {data}\n\n".encode())
            cursor = row["seq"]
        if records:
            h.wfile.flush()
            heartbeat = time.monotonic()
        elif time.monotonic() - heartbeat > 8:
            h.wfile.write(b": heartbeat\n\n")
            h.wfile.flush()
            heartbeat = time.monotonic()
        time.sleep(.15)
    return True


def manifest(service, data, kind, project=None):
    ws = service.workspace
    with ws.media_guard:
        identifier = new_id("package")
        if kind in ("backup", "incoming"):
            from .workspace import sha
            digest = sha(data)
            cache = ws.root / "cache"
            cache.mkdir(exist_ok=True)
            (cache / (identifier + ".zip")).write_bytes(data)
        else:
            digest = ws.put_blob(data)
        with ws.transaction(write=True) as db:
            db.execute("INSERT INTO manifests VALUES (?,?,?,?,?,?)", (identifier, project, kind, digest, len(data), timestamp()))
        return {"package_id": identifier, "download_url": f"/api/v2/manifests/{identifier}/download",
                "sha256": digest, "bytes": len(data), "kind": kind}


def package_data(service, identifier):
    with service.workspace.transaction() as db:
        row = db.execute("SELECT * FROM manifests WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise WorkbenchError(404, "package_not_found", "没有找到此资料包。")
    if row["kind"] in ("backup", "incoming"):
        from .workspace import sha
        data = (service.workspace.root / "cache" / (row["id"] + ".zip")).read_bytes()
        if sha(data) != row["blob"]:
            raise WorkbenchError(409, "package_damaged", "导入缓存校验失败。")
        return data
    return service.workspace.read_blob(row["blob"])


def write(h, path):
    service, ws = h.server.service, h.server.service.workspace
    collab, production = Collaboration(service), Production(service)
    key = h.headers.get("Idempotency-Key", "")
    status, result = 200, None
    if path == "/api/v2/connections" and h.command == "POST":
        result = Connections(ws).save(key, h.json_body())
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/(art-settings|location|characters|materials|handoffs|setting-impact|title)", path):
        action = {"art-settings": project_art.save_settings, "location": project_art.save_location,
                  "characters": project_art.add_character, "materials": project_art.save_material,
                  "handoffs": project_art.prepare_handoff, "setting-impact": project_art.record_setting_review,
                  "title": project_art.rename_project}[match[2]]
        result = action(service, key, match[1], h.json_body())
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/materials/({ID})", path):
        result = project_art.save_material(service, key, match[1], h.json_body(), match[2])
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/first-action", path):
        result = project_art.prepare_action(service, key, match[1], h.json_body())
        status = 202
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/game-delivery/(preview|apply|compare)", path):
        from .game_delivery import apply_delivery, compare, preview
        body = h.json_body()
        if match[2] == 'apply':
            result = apply_delivery(service,key,match[1],body)
        else:
            result = (preview if match[2] == 'preview' else compare)(service,match[1],body)
    elif match := re.fullmatch(rf"/api/v2/versions/({ID})/annotations", path):
        result = project_art.add_annotation(service, key, match[1], h.json_body())
        status = 201
    elif match := re.fullmatch(rf"/api/v2/handoffs/({ID})/submit", path):
        body = h.json_body()
        result = project_art.submit_handoff(service, match[1], body.get("params"),
                                            body.get("transport") if body.get("transport") in ("mcp", "cli") else "workbench", body.get("refs"))
        h.server.worker.wake()
        status = 202
    elif path == "/api/v2/connections/probe":
        result = Connections(ws).probe(h.json_body())
    elif path == "/api/v2/open-sample" and h.command == "POST":
        h.json_body()
        result = project_art.open_sample(service)
    elif match := re.fullmatch(rf"/api/v2/conversations/({ID})/settings", path):
        result = collab.set_settings(key, match[1], h.json_body())
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/model-settings", path):
        result = collab.set_settings(key, match[1], h.json_body(), project_level=True)
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/method-packages/(publish|default|retire)", path):
        from .method_packs import MethodPacks
        packs = MethodPacks(service)
        result = {"publish": packs.publish, "default": packs.set_default, "retire": packs.retire}[match[2]](
            key, match[1], h.json_body())
    elif match := re.fullmatch(rf"/api/v2/plans/({ID})/(decision|resolve-review)", path):
        from .plans import Plans
        plans = Plans(service)
        result = (plans.decide if match[2] == "decision" else plans.resolve_review)(key, match[1], h.json_body())
        h.server.worker.wake()
        if agent := getattr(h.server, "agent", None):
            agent.wake()
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/refinements/preview", path):
        from .refinements import Refinements
        result = Refinements(service).preview(key, match[1], h.json_body())
    elif match := re.fullmatch(rf"/api/v2/refinements/({ID})/submit", path):
        from .refinements import Refinements
        result = Refinements(service).submit(key, match[1], h.json_body())
        h.server.worker.wake()
    elif path == "/api/v2/projects" and h.command == "POST":
        body = h.json_body()
        result = service.create_project(key, body.get("title"), body.get("kind", "art"))
        status = 201
    elif path == "/api/v2/connections/import-legacy" and h.command == "POST":
        result = Connections(ws).import_legacy(key, legacy_root(h.json_body().get("root")))
    elif match := re.fullmatch(rf"/api/v2/connections/({ID})/check", path):
        h.json_body()
        result = Connections(ws).check(key, match[1])
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/conversations", path):
        result = collab.create(key, match[1], h.json_body().get("title", "新对话"))
        status = 201
    elif match := re.fullmatch(rf"/api/v2/conversations/({ID})/messages", path):
        result = collab.send(key, match[1], h.json_body())
        if agent := getattr(h.server, "agent", None):
            agent.wake()
        status = 202
    elif match := re.fullmatch(rf"/api/v2/turns/({ID})/control", path):
        result = collab.control(key, match[1], h.json_body().get("action"))
        if agent := getattr(h.server, "agent", None):
            agent.wake()
    elif match := re.fullmatch(rf"/api/v2/turns/({ID})/queue", path):
        result = collab.queue(key, match[1], h.json_body())
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/references", path):
        body = h.json_body()
        result = collab.add_reference(key, match[1], body.get("version_id"), body.get("purpose"), body.get("note", ""),
                                     scope=body.get("scope"))
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/references/({ID})", path):
        result = collab.update_reference(key,match[1],match[2],h.json_body())
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/spec", path):
        body = h.json_body()
        result = collab.publish_spec(key, match[1], body.get("text"), body.get("expected_rev"))
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/examples", path):
        from .method_examples import load_example
        from .service import project_for
        from .workspace import sha
        body = h.json_body()
        example = load_example(body.get("example_id"), body.get("variant", "normal"))
        if example.variant == "negative":
            raise WorkbenchError(422, "example_negative", "反例只用于方法说明，不能作为正式制作输入。")
        project = match[1]
        def reserve(db):
            if project_for(db, project)["kind"] != "experiment":
                raise WorkbenchError(409, "example_requires_experiment", "请在独立试验中运行方法示例。")
            return {"example": example.id, "variant": example.variant}
        ws.command(f"{project}.example", key, {"example": example.id, "variant": example.variant}, reserve)
        job_key = "example:" + sha(key.encode("utf-8"))
        refs = []
        base = None
        for role, data in example.inputs.items():
            imported = service.import_png(project, job_key + ":" + sha(role.encode())[:20],
                                          example.title[:60] + " · " + role[:20] + ".png", data)
            if role == "source":
                base = imported["version"]["id"]
            else:
                refs.append({"version_id": imported["version"]["id"], "role": role})
        result = production.submit(job_key + ":work", project, example.method, base, example.params, refs)
        h.server.worker.wake()
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/imports", path):
        from .importing import import_media, MAX_BYTES
        name = unquote(h.headers.get("X-File-Name", ""), errors="strict")
        result = import_media(service, match[1], key, name, h.read_body(MAX_BYTES))
        status = 201
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/import-batch", path):
        from .batch_intake import import_batch, MAX_BYTES
        result = import_batch(service, match[1], key, h.read_body(MAX_BYTES + 128 * 1024))
        status = 201
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/classify-batch", path):
        from .batch_intake import classify_batch
        result = classify_batch(service, match[1], key, h.json_body())
    elif path == "/api/v2/work-orders":
        body = h.json_body()
        result = production.submit(key, body.get("project_id"), body.get("method"), body.get("base_version_id"),
                                   body.get("params", body.get("rect", {})), body.get("refs", []), title=body.get("title"))
        h.server.worker.wake()
        status = 202
    elif path == "/api/v2/work-orders/batch":
        body = h.json_body()
        result = production.batch(key, body.get("project_id"), body.get("method"), body.get("items"), body.get("params"))
        status = 202
    elif path == "/api/v2/adoptions/batch":
        result = production.adopt_batch(key, h.json_body().get("items"))
    elif match := re.fullmatch(rf"/api/v2/assets/({ID})/(metadata|trash)", path):
        from .asset_management import update_asset
        result = update_asset(service, key, match[1], h.json_body(), trash=match[2] == "trash")
    elif match := re.fullmatch(rf"/api/v2/work-orders/({ID})/control", path):
        result = production.control(key, match[1], h.json_body())
    elif match := re.fullmatch(rf"/api/v2/work-orders/({ID})/notes", path):
        from .knowledge import publish_note, save_note
        body = h.json_body()
        result = publish_note(service, key, match[1], body.get("rev")) if body.get("publish") is True else (
            save_note(service, key, match[1], body.get("text")))
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/budget", path):
        body = h.json_body()
        maximum = body.get("max_requests")
        if "max_requests" not in body or (maximum is not None and (type(maximum) is not int or not 0 <= maximum <= 9_007_199_254_740_991)):
            raise WorkbenchError(422, "invalid_budget", "不限额请留空，或填写非负整数。")
        def apply(db):
            from .service import project_for
            project_for(db, match[1])
            prior = db.execute("SELECT max_requests FROM project_limits WHERE project_id=?", (match[1],)).fetchone()
            db.execute("""INSERT INTO project_limits(project_id,max_requests) VALUES (?,?)
                       ON CONFLICT(project_id) DO UPDATE SET max_requests=excluded.max_requests""", (match[1], maximum))
            from .workspace import event
            event(db, match[1], "project.request_limit_changed", match[1],
                  previous_limit=prior[0] if prior else None, max_requests=maximum)
            return dict(db.execute("SELECT * FROM project_limits WHERE project_id=?", (match[1],)).fetchone())
        result = ws.command(f"{match[1]}.budget", key, body, apply)
    elif re.fullmatch(rf"/api/v2/versions/({ID})/reviews", path) or path == "/api/v2/reviews":
        body = h.json_body()
        version_id = re.fullmatch(rf"/api/v2/versions/({ID})/reviews", path)
        version_id = version_id[1] if version_id else body.get("version_id")
        from .service import label, version_for
        verdict = {"usable": "adoptable", "needs_changes": "revise"}.get(body.get("verdict"), body.get("verdict"))
        if verdict not in ("adoptable", "revise", "reject"):
            raise WorkbenchError(422, "invalid_review", "请选择可采用、需修改或退回。")
        note = str(body.get("note", ""))[:8000]
        def apply(db):
            version = version_for(db, version_id, body.get("project_id"))
            review = new_id("review")
            db.execute("INSERT INTO reviews VALUES (?,?,?,?,?,?)",
                       (review, version_id, verdict, note, serialize(body.get("region", {})), timestamp()))
            event(db, version["project_id"], "version.reviewed", version_id, review_id=review)
            return {"id": review, "version_id": version_id, "verdict": verdict, "note": note}
        result = ws.command(f"{version_id}.review", key, body, apply)
    elif path.startswith("/api/v2/maintenance") or path.startswith("/api/v2/check") or re.fullmatch(
        rf"/api/v2/projects/({ID})/(portable|archive)", path
    ) or path == "/api/v2/legacy/import":
        return lifecycle_write(h, path)
    else:
        return False
    h.send_json(status, result)
    return True


def lifecycle_write(h, path):
    from .lifecycle import Lifecycle
    service, ws = h.server.service, h.server.service.workspace
    lifecycle = Lifecycle(service)
    key, result = h.headers.get("Idempotency-Key", ""), None
    if path == "/api/v2/maintenance/backup":
        h.json_body()
        result = manifest(service, lifecycle.backup(), "backup")
    elif path == "/api/v2/maintenance/packages":
        data = h.read_body(512 * 1024 * 1024)
        preview = lifecycle.preview_package(data)
        result = {**manifest(service, data, "incoming"), "preview": preview}
    elif path == "/api/v2/maintenance/restore":
        body = h.json_body()
        result = lifecycle.restore(package_data(service, body.get("package_id")), Path(body.get("target", "")))
    elif path == "/api/v2/maintenance/import-project":
        body = h.json_body()
        result = lifecycle.import_project(key, package_data(service, body.get("package_id")), body.get("title"))
    elif path == "/api/v2/maintenance/cleanup":
        result = lifecycle.cleanup(key, h.json_body().get("digests", []))
    elif path == "/api/v2/maintenance/purge":
        body = h.json_body()
        result = lifecycle.purge(key, body.get("digests", []), confirmed=body.get("confirmed", False))
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/portable", path):
        h.json_body()
        result = manifest(service, lifecycle.export_project(match[1]), "portable", match[1])
    elif match := re.fullmatch(rf"/api/v2/projects/({ID})/archive", path):
        result = lifecycle.archive(key, match[1], h.json_body().get("archived", True))
    elif path == "/api/v2/legacy/import":
        from .legacy import LegacyImporter
        body = h.json_body()
        root = legacy_root(body.get("root"))
        result = LegacyImporter(service, root).import_selected(
            key, body.get("conversation_ids", []), body.get("upload_ids"), body.get("artifact_ids"),
        )
    elif path == "/api/v2/checkouts":
        result = lifecycle.checkout(key, h.json_body().get("version_id"))
        result["download_url"] = f"/api/v2/checkouts/{result['checkout_id']}/download"
    elif match := re.fullmatch(rf"/api/v2/checkins/({ID})", path):
        result = lifecycle.checkin(key, match[1], h.read_body(128 * 1024 * 1024))
    else:
        return False
    h.send_json(200, result)
    return True
