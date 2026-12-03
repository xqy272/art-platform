"""Shared typed work orders, bounded publication and approved media requests."""
from __future__ import annotations

import base64
from io import BytesIO
import json
import logging
from pathlib import PurePosixPath
from threading import Event, Thread
from urllib.parse import urlsplit
from urllib.request import Request, build_opener
from uuid import uuid4

from PIL import Image

from .connections import Connections, NoRedirect
from .errors import WorkbenchError
from .media import CROP_METHOD, open_png
from .references import freeze_reference, reference_label, reference_shape
from .service import media_publication, project_for, project_spec_for, version_for
from .workspace import event, new_id, serialize, sha, timestamp

log = logging.getLogger(__name__)
PROVIDER_METHODS = {"provider.generate@1", "provider.edit@1", "provider.video@1"}


class Production:
    def __init__(self, service):
        self.service, self.ws = service, service.workspace
        self.connections = Connections(self.ws)

    def submit(self, key, project, method, base, params, refs=None, *, origin_turn=None, plan_link=None, title=None, handoff_link=None):
        from .plans import bind_step, guarded_step
        from .method_packs import MethodPacks
        from .model_selection import frozen_config
        from .naming import title_value, artifact_title
        title = title_value(title)
        if method not in {item["id"] for item in self.service.methods()}:
            raise WorkbenchError(422, "method_unavailable", "此工序尚未接入。")
        if not isinstance(params, dict) or len(serialize(params)) > 32_000:
            raise WorkbenchError(422, "invalid_parameters", "工序参数需要有效对象。")
        refs = [] if refs is None else refs
        if not isinstance(refs, list) or len(refs) > 260:
            raise WorkbenchError(422, "invalid_references", "参考数量或格式无效。")
        raw_refs = refs
        typed = any(isinstance(ref, dict) and (set(ref) - {"version_id", "role", "purpose"}
                    or {"role", "purpose"} <= set(ref)) for ref in refs)
        shapes = [reference_shape(ref, recipe=True) for ref in refs]
        # Preserve established command fingerprints for unscoped recipe ports.
        identity_refs = refs if typed else [{"version_id": ref["version_id"],
                          "role": ref.get("role", ref.get("purpose", "reference"))} for ref in refs]
        refs = shapes
        if base and any(r["role"] == "source" and r["version_id"] != base for r in refs):
            raise WorkbenchError(409, "source_reference_changed", "修改起点与 source 引用不一致，请明确选择同一版本。")
        if method == CROP_METHOD:
            return self.service.crop(project, key, base, params, origin_turn=origin_turn,
                                     refs=raw_refs, receipt_identity=identity_refs
                                     if typed or any("purpose" in r for r in raw_refs) else [], plan_link=plan_link, title=title)
        config = self.connections.selected("video" if method == "provider.video@1" else "image",
                                            params.get("connection_id")) if method in PROVIDER_METHODS else None
        if origin_turn:
            with self.ws.transaction() as db:
                source = db.execute("""SELECT t.context,c.project_id FROM chat_turns t JOIN conversations c
                                       ON c.id=t.conversation_id WHERE t.id=?""", (origin_turn,)).fetchone()
                if source is None or source["project_id"] != project:
                    raise WorkbenchError(404, "turn_not_found", "制作发起轮不属于当前项目。")
                context = json.loads(source["context"])
                if method in PROVIDER_METHODS and "models" in context:
                    config = frozen_config(db, context["models"], "video" if method == "provider.video@1" else "image")
                    if params.get("connection_id") not in (None, config["id"]):
                        raise WorkbenchError(409, "model_selection_changed", "工作必须使用本轮已冻结的媒体连接。")
        if method in PROVIDER_METHODS:
            if ((method == "provider.generate@1" and (base or refs))
                    or (method == "provider.video@1" and any(r["role"] not in ("source", "last_frame") for r in refs))
                    or any("region" in r or "frames" in r or "time" in r for r in refs)):
                raise WorkbenchError(422, "provider_reference_not_supported",
                                     "此连接不能按该输入范围制作。请先本地提取指定参考，或选择支持的工序。")
            if not isinstance(params.get("prompt"), str) or not 0 < len(params["prompt"]) <= 12000:
                raise WorkbenchError(422, "prompt_required", "需要明确的图像制作要求。")
            if method == "provider.edit@1" and not base:
                raise WorkbenchError(422, "base_required", "参考编辑需要指定修改起点。")
            if method == "provider.edit@1" and config["defaults"].get("image_edit") is False:
                raise WorkbenchError(422, "image_edit_unavailable", "此图像连接只允许文生图。请改选支持参考编辑的连接。")
            if method == "provider.edit@1" and params.get("hard_preserve") and not any(r["role"] == "mask" for r in refs):
                raise WorkbenchError(422, "edit_mask_required", "硬保留需要指定可写灰度蒙版。")
            if "action_sheet" in params:
                action_sheet = params["action_sheet"]
                if method != "provider.generate@1" or not isinstance(action_sheet, dict) or type(action_sheet.get("fps")) is not int or not 1 <= action_sheet["fps"] <= 60:
                    raise WorkbenchError(422, "invalid_action_sheet", "动作帧率需要为 1 到 60 的整数。")
        payload = {"method": method, "base_version_id": base, "params": params, "refs": identity_refs,
                   **({"plan": plan_link} if plan_link else {}), **({"title": title} if title else {}),
                   **({"handoff_id": handoff_link["id"]} if handoff_link else {})}
        pack = MethodPacks(self.service).selected(project, method)

        def apply(db):
            project_for(db, project)
            plan = guarded_step(db, plan_link)
            handoff = None
            if handoff_link:
                from .project_art import handoff_for
                handoff = handoff_for(db, handoff_link["id"])
                if (handoff["project_id"], handoff["method"], handoff["version_id"]) != (project, method, base) or handoff["work_id"]:
                    raise WorkbenchError(409, "handoff_already_received", "此说明已登记制作或与当前输入不匹配。")
            frozen_params = params
            base_name = None
            if base:
                base_version = version_for(db, base, project)
                base_name = db.execute("SELECT name FROM assets WHERE id=?", (base_version["asset_id"],)).fetchone()[0]
                if method == "local.canvas@1":
                    meta = db.execute("SELECT kind FROM version_metadata WHERE version_id=?", (base,)).fetchone()
                    if meta and meta[0] not in ("image", "pixel"):
                        raise WorkbenchError(422, "static_image_required", "画布适配只处理静态图，请按帧修改动画画布。")
                if method == "export.godot@1" and "manifest" not in params:
                    details = db.execute("SELECT detail FROM version_metadata WHERE version_id=?", (base,)).fetchone()
                    frozen_params = {**params, "manifest": json.loads(details[0]) if details else {
                        "kind": "image", "width": base_version["width"], "height": base_version["height"], "primary_file": "source",
                    }}
            frozen_refs = [freeze_reference(db, project, ref) for ref in refs]
            work, now = new_id("work"), timestamp()
            state = "waiting_approval" if config else "queued"
            db.execute(
                """INSERT INTO work_orders (id,project_id,base_version_id,method,params,refs,state,created_at,updated_at,
                    connection_id,connection_rev,origin_turn,context_snapshot,scope) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (work, project, base, method, serialize(frozen_params), serialize(frozen_refs), state, now, now,
                 config["id"] if config else None, config["config_version"] if config else None, origin_turn,
                 serialize({"spec": (handoff["spec"] if handoff else json.loads(plan["detail"])["spec"]
                                     if plan else project_spec_for(db, project)),
                            "method_pack": (handoff["method_pack"] if handoff else json.loads(plan["step_detail"]).get("method_pack")
                                            if plan else pack),
                            "display": {"title": artifact_title(method, params, base_name=base_name, explicit=title)},
                            **({"handoff": {**handoff_link, "host": handoff["host"], "annotations": handoff["annotations"]}} if handoff else {}),
                            **({"plan": plan_link} if plan_link else {})}),
                 serialize(params["scope"]) if method == "local.refine@1" and "scope" in params else "default"),
            )
            event(db, project, "work.proposed" if config else "work.queued", work, method=method)
            if handoff:
                db.execute("UPDATE art_handoffs SET work_id=? WHERE id=?", (work, handoff["id"]))
                event(db, project, "handoff.received", handoff["id"], work_id=work, transport=handoff_link["transport"])
            bind_step(db, plan_link, work)
            result = {"id": work, "project_id": project, "state": state, "method": method}
            if config:
                result["proposal_hash"] = self.proposal(db.execute("SELECT * FROM work_orders WHERE id=?", (work,)).fetchone())
                result["connection"] = {"name": config["name"], "model": config["model"], "base_url": config["base_url"]}
            return result
        return self.ws.command(f"{project}.production.submit", key, payload, apply)

    def batch(self, key, project, method, items, defaults=None):
        if not isinstance(items, list) or not 1 <= len(items) <= 128:
            raise WorkbenchError(422, "invalid_batch", "一次批量制作需要 1 到 128 项。")
        result = []
        for index, item in enumerate(items):
            try:
                if not isinstance(item, dict):
                    raise WorkbenchError(422, "invalid_batch_item", "制作项格式无效。")
                work = self.submit(key[:100] + ":" + str(index), project, method, item.get("base_version_id"),
                                   {**(defaults or {}), **item.get("params", {})}, item.get("refs", []))
                result.append({"index": index, "work": work})
            except WorkbenchError as exc:
                result.append({"index": index, "error": exc.as_dict()})
        return {"items": result}

    def adopt_batch(self, key, items):
        if not isinstance(items, list) or not 1 <= len(items) <= 128:
            raise WorkbenchError(422, "invalid_batch", "一次采用需要 1 到 128 项。")
        if any(not isinstance(i, dict) for i in items) or len({i.get("asset_id") for i in items}) != len(items):
            raise WorkbenchError(422, "duplicate_adoption", "采用清单不能重复包含同一个作品。")
        def apply(db):
            from .service import adoption_for
            prepared = []
            for item in items:
                version = version_for(db, item.get("version_id"))
                if version["asset_id"] != item.get("asset_id"):
                    raise WorkbenchError(404, "version_not_found", "采用清单的作品和版本不匹配。")
                before = adoption_for(db, version["asset_id"])
                if before["adoption_rev"] != item.get("expected_rev"):
                    raise WorkbenchError(412, "adoption_changed", "批量采用中有作品已变化，整批尚未采用。", **before)
                prepared.append((version, before["adoption_rev"] + 1))
            result = []
            for version, rev in prepared:
                db.execute("""INSERT INTO adoption VALUES (?,'default',?,?)
                           ON CONFLICT(asset_id,slot) DO UPDATE SET version_id=excluded.version_id,rev=excluded.rev""",
                           (version["asset_id"], version["id"], rev))
                db.execute("INSERT INTO adoption_history VALUES (?,'default',?,?,?)",
                           (version["asset_id"], rev, version["id"], timestamp()))
                event(db, version["project_id"], "asset.adopted", version["asset_id"], version_id=version["id"], adoption_rev=rev)
                result.append({"asset_id": version["asset_id"], "version_id": version["id"], "adoption_rev": rev})
            return {"items": result}
        return self.ws.command("adoptions.batch", key, {"items": items}, apply)

    @staticmethod
    def proposal(row):
        identity = {k: row[k] for k in (
            "id", "method", "base_version_id", "params", "refs", "plan_rev", "connection_id", "connection_rev",
        )}
        if row["context_snapshot"] != "{}":
            identity["context_snapshot"] = row["context_snapshot"]
        return sha(serialize(identity).encode())

    def require_provider_space(self, method):
        self.ws.require_space((256 if method == "provider.video@1" else 64) * 1024 * 1024)

    def control(self, key, identifier, body):
        action = body.get("action")
        if action not in ("approve", "stop", "resume", "steer"):
            raise WorkbenchError(422, "invalid_control", "无法识别此制作操作。")

        def apply(db):
            row = db.execute("SELECT * FROM work_orders WHERE id=?", (identifier,)).fetchone()
            if not row:
                raise WorkbenchError(404, "work_not_found", "没有找到此工作。")
            state = row["state"]
            if action == "approve":
                if state != "waiting_approval" or body.get("proposal_hash") != self.proposal(row):
                    raise WorkbenchError(409, "proposal_changed", "制作提案已变化，请重新核对。")
                db.execute("INSERT OR IGNORE INTO project_limits(project_id) VALUES (?)", (row["project_id"],))
                limit = db.execute("SELECT * FROM project_limits WHERE project_id=?", (row["project_id"],)).fetchone()
                if limit["max_requests"] is not None and limit["reserved"] + limit["settled"] >= limit["max_requests"]:
                    raise WorkbenchError(409, "request_budget_reached", "已达到你设置的累计请求上限，可在设置中调整或取消限制。")
                self.require_provider_space(row["method"])
                request, now = new_id("external"), timestamp()
                db.execute("UPDATE project_limits SET reserved=reserved+1 WHERE project_id=?", (row["project_id"],))
                db.execute(
                    """INSERT INTO external_requests
                    (id,work_id,connection_id,connection_rev,operation,request_hash,client_key,state,approved,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,'prepared',?,?,?)""",
                    (request, identifier, row["connection_id"], row["connection_rev"], row["method"],
                     self.proposal(row), new_id("request"), "user:" + key, now, now),
                )
                state = "queued"
                db.execute("UPDATE work_orders SET state='queued',updated_at=? WHERE id=?", (now, identifier))
            elif action == "stop":
                if state not in ("ready", "failed", "stopped"):
                    state = "stopped"
                    db.execute("UPDATE work_orders SET state='stopped',epoch=epoch+1,updated_at=? WHERE id=?",
                               (timestamp(), identifier))
                    unused = db.execute(
                        "SELECT id FROM external_requests WHERE work_id=? AND state='prepared'", (identifier,),
                    ).fetchall()
                    for external in unused:
                        db.execute("UPDATE external_requests SET state='cancelled' WHERE id=?", (external["id"],))
                        db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-1) WHERE project_id=?", (row["project_id"],))
            elif action == "resume":
                if state not in ("failed", "stopped", "paused", "interrupted", "acceptance_unknown"):
                    raise WorkbenchError(409, "work_not_resumable", "此工作当前不需要恢复。")
                if row["method"] in PROVIDER_METHODS:
                    request = db.execute("SELECT * FROM external_requests WHERE work_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1",
                                         (identifier,)).fetchone()
                    if not request or not (request["state"] in ("prepared", "completed") or (
                        row["method"] == "provider.video@1" and request["provider_id"] and request["state"] != "rejected"
                    )):
                        raise WorkbenchError(409, "acceptance_unknown", "原生成请求需要核对，未自动重发。")
                    self.require_provider_space(row["method"])
                state = "queued"
                db.execute("UPDATE work_orders SET state='queued',epoch=epoch+1,error_code=NULL,error_message=NULL,updated_at=? WHERE id=?",
                           (timestamp(), identifier))
                linked = db.execute("""SELECT s.plan_id,s.plan_rev,s.step_id,p.turn_id FROM art_plan_steps s
                    JOIN art_plans p ON p.id=s.plan_id AND p.rev=s.plan_rev WHERE s.work_id=?""", (identifier,)).fetchone()
                if linked:
                    from .work_results import register_wait
                    db.execute("UPDATE art_plans SET state='running',updated_at=? WHERE id=? AND rev=?",
                               (timestamp(), linked["plan_id"], linked["plan_rev"]))
                    db.execute("UPDATE art_plan_steps SET state='submitted' WHERE work_id=?", (identifier,))
                    db.execute("UPDATE chat_turns SET state='waiting_work',epoch=epoch+1,updated_at=? WHERE id=?",
                               (timestamp(), linked["turn_id"]))
                    register_wait(db, linked["plan_id"], linked["plan_rev"], linked["step_id"], identifier)
            else:
                if body.get("seen_plan_rev") != row["plan_rev"] or not isinstance(body.get("params"), dict):
                    raise WorkbenchError(409, "plan_changed", "补充的计划起点已变化，请核对后再发送。")
                if state in ("running", "acceptance_unknown") and row["method"] in PROVIDER_METHODS:
                    raise WorkbenchError(409, "request_already_sent", "远端请求已经派发。保留此工作，补充可用于下一次候选。")
                if state not in ("queued", "waiting_approval"):
                    raise WorkbenchError(409, "work_not_editable", "当前工作无法直接改参数，请从明确版本建立新候选。")
                if len(serialize(body["params"])) > 32_000 or set(body["params"]) & {"connection_id", "api_key", "command", "base_url"}:
                    raise WorkbenchError(422, "invalid_parameters", "补充不能修改连接或使用超长参数。")
                if row["method"] == CROP_METHOD:
                    from .media import crop_rect
                    version = version_for(db, row["base_version_id"], row["project_id"])
                    crop_rect(body["params"], version["width"], version["height"])
                supplement = None
                if body.get("steer_turn_id"):
                    supplement = db.execute("""SELECT t.*,m.refs FROM chat_turns t JOIN messages m ON m.id=t.message_id
                                               WHERE t.id=?""", (body["steer_turn_id"],)).fetchone()
                    if (not supplement or supplement["mode"] != "steer"
                            or json.loads(supplement["context"]).get("active_turn_id") != row["origin_turn"]
                            or supplement["state"] not in ("received", "seen_model")):
                        raise WorkbenchError(409, "supplement_changed", "补充的目标或状态已变化。")
                    if json.loads(supplement["refs"]):
                        raise WorkbenchError(409, "supplement_requires_new_input",
                                             "附图补充已供读取，但需要新输入范围；请据此建立下一份候选。原工作未改。")
                if row["method"] in PROVIDER_METHODS:
                    unstarted = db.execute("SELECT id FROM external_requests WHERE work_id=? AND state='prepared'",
                                           (identifier,)).fetchall()
                    for external in unstarted:
                        db.execute("UPDATE external_requests SET state='cancelled',updated_at=? WHERE id=?",
                                   (timestamp(), external["id"]))
                    if unstarted:
                        db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-?) WHERE project_id=?",
                                   (len(unstarted), row["project_id"]))
                    state = "waiting_approval"
                db.execute("UPDATE work_orders SET params=?,plan_rev=plan_rev+1,state=?,updated_at=? WHERE id=?",
                           (serialize(body["params"]), state, timestamp(), identifier))
                if supplement:
                    receipt = {"work_id": identifier, "base_version_id": row["base_version_id"],
                               "from_rev": row["plan_rev"], "effective_rev": row["plan_rev"] + 1,
                               "params": body["params"], "refs": [], "state": "applied"}
                    db.execute("UPDATE chat_turns SET state='applied',receipt=?,updated_at=? WHERE id=?",
                               (serialize(receipt), timestamp(), supplement["id"]))
                    db.execute("""INSERT INTO steer_receipts VALUES(?,?,'applied',?,?)
                        ON CONFLICT(steer_turn_id) DO UPDATE SET state='applied',detail=excluded.detail""",
                        (supplement["id"], row["origin_turn"], serialize(receipt), timestamp()))
                    db.execute("INSERT INTO work_intents VALUES(?,?,?,?,?,'applied',?)",
                               (new_id("intent"), identifier, row["plan_rev"], "supplement", serialize(receipt), timestamp()))
            event(db, row["project_id"], "work." + action, identifier)
            return {"id": identifier, "state": state,
                    **({"effective_rev": row["plan_rev"] + 1, "steer_turn_id": supplement["id"]}
                       if action == "steer" and supplement else {})}
        return self.ws.command(f"{identifier}.control", key, body, apply)

    def inputs(self, row):
        inputs = {}
        with self.ws.transaction() as db:
            refs = json.loads(row["refs"])
            if row["base_version_id"]:
                refs = [{"version_id": row["base_version_id"], "role": "source"}, *refs]
            metadata = []
            for ref in refs:
                version = version_for(db, ref["version_id"], row["project_id"])
                extra = db.execute("SELECT * FROM version_metadata WHERE version_id=?", (version["id"],)).fetchone()
                metadata.append((ref["role"], version["blob"], dict(extra) if extra else None))
        for role, digest, extra in metadata:
            input_key, index = role, 2
            while input_key in inputs:
                input_key = role + "_" + str(index)
                index += 1
            inputs[input_key] = self.ws.read_blob(digest)
            if extra:
                files = json.loads(extra["files"])
                for name, value in files.items():
                    target = name if name not in inputs else input_key + "/" + name
                    inputs[target] = self.ws.read_blob(value if isinstance(value, str) else value["sha256"])
                inputs[role + ".metadata.json"] = extra["detail"].encode()
                if row["method"] == "video.extract@1":
                    for value in files.values():
                        raw = self.ws.read_blob(value if isinstance(value, str) else value["sha256"])
                        if raw[4:8] == b"ftyp" or raw[:4] == b"\x1aE\xdf\xa3":
                            inputs["source"] = raw
                            break
        return inputs

    def claim(self):
        with self.ws.transaction(write=True) as db:
            row = db.execute(
                """SELECT * FROM work_orders WHERE state='queued' AND method!=?
                   ORDER BY created_at,id LIMIT 1""", (CROP_METHOD,),
            ).fetchone()
            if not row:
                return None
            db.execute("UPDATE work_orders SET state='running',attempt=attempt+1,updated_at=? WHERE id=?",
                       (timestamp(), row["id"]))
            event(db, row["project_id"], "work.running", row["id"])
            return {**dict(row), "attempt": row["attempt"] + 1}

    def run(self, row):
        try:
            params, inputs = json.loads(row["params"]), self.inputs(row)
            if row["method"] in PROVIDER_METHODS:
                if row["method"] == "provider.video@1":
                    from .video_provider import run_video
                    files, metadata = run_video(self, row, params, inputs)
                else:
                    files, metadata = self.run_image(row, params, inputs)
            else:
                from .pipeline_media import execute
                result = execute(row["method"], inputs, params)
                files, metadata = result.files, result.metadata
            self.publish(row, files, metadata)
        except WorkbenchError as exc:
            state = "acceptance_unknown" if exc.code in ("provider_connection_lost", "provider_invalid_response", "provider_incomplete") else "failed"
            if exc.code == "workspace_disk_full":
                state = "paused"
                with self.ws.transaction(write=True) as db:
                    dispatch = db.execute("UPDATE external_requests SET state='acceptance_unknown',updated_at=? "
                                          "WHERE work_id=? AND state='submitting'", (timestamp(), row["id"])).rowcount
                if dispatch:
                    state = "acceptance_unknown"
            self.fail(row, exc.code, str(exc), state)
        except (ValueError, TypeError, KeyError) as exc:
            self.fail(row, "invalid_method_input", "工序输入或参数无法执行：" + str(exc)[:220])
        except Exception:
            log.exception("Media method failed")
            self.fail(row, "method_failed", "制作工序未能完成，原件与已有版本仍可使用。")

    def fail(self, row, code, message, state="failed"):
        with self.ws.transaction(write=True) as db:
            updated = db.execute(
                """UPDATE work_orders SET state=?,error_code=?,error_message=?,updated_at=?
                   WHERE id=? AND state='running' AND epoch=? AND attempt=?""",
                (state, code, message, timestamp(), row["id"], row["epoch"], row["attempt"]),
            ).rowcount
            if updated:
                event(db, row["project_id"], "work." + state, row["id"], code=code)

    def publish(self, row, files, metadata):
        with self.ws.media_guard:
            files = {str(name): data for name, data in files.items()}
            if any(PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts or "\\" in name
                   or not isinstance(data, bytes) for name, data in files.items()):
                raise WorkbenchError(422, "invalid_output", "工序输出包含无效文件名或类型。")
            primary = "primary.png" if "primary.png" in files else next((n for n in files if n.endswith(".png")), None)
            if primary is None:
                raise WorkbenchError(422, "preview_missing", "工序没有生成可校验的预览。原始文件仍保留。")
            with open_png(files[primary]) as image:
                width, height = image.size
            from .quality import version_report
            metadata = {**metadata, "quality_report": version_report(files, metadata, primary),
                        "production_context": json.loads(row["context_snapshot"])}
            blobs = {name: self.ws.put_blob(data) for name, data in files.items()}
            with self.ws.transaction(write=True) as db:
                changed = db.execute(
                    """UPDATE work_orders SET state='ready',updated_at=?
                       WHERE id=? AND state='running' AND epoch=? AND attempt=?""",
                    (timestamp(), row["id"], row["epoch"], row["attempt"]),
                ).rowcount
                if not changed:
                    return
                base = version_for(db, row["base_version_id"], row["project_id"]) if row["base_version_id"] else None
                asset = base["asset_id"] if base else new_id("asset")
                now, version = timestamp(), new_id("version")
                if not base:
                    params = json.loads(row["params"])
                    from .naming import artifact_title
                    name = artifact_title(row["method"], params, explicit=json.loads(row["context_snapshot"]).get("display", {}).get("title"))
                    db.execute("INSERT INTO assets VALUES (?,?,?,?)", (asset, row["project_id"], name, now))
                db.execute("INSERT INTO versions VALUES (?,?,?,?,?,?,?,?,?)",
                           (version, asset, row["base_version_id"], row["id"], width, height,
                            blobs[primary], len(files[primary]), now))
                db.execute("INSERT INTO version_metadata VALUES (?,?,?,?)",
                           (version, metadata.get("media_kind", "image"), serialize(metadata), serialize(blobs)))
                if row["method"] == "local.refine@1" and base:
                    slot = db.execute("SELECT * FROM version_slots WHERE version_id=?", (base["id"],)).fetchone()
                    if slot:
                        db.execute("INSERT INTO version_slots VALUES(?,?,?,?)",
                                   (version, slot["object_key"], slot["slot"], slot["spec"]))
                event(db, row["project_id"], "asset.version_ready", asset, version_id=version, work_id=row["id"])
                if metadata.get("media_kind") == "character":
                    filter_slot = metadata.get("refinement", {}).get("scope", {}).get("clip_id") if row["method"] == "local.refine@1" else None
                    self.publish_clips(db, row, asset, metadata, blobs, files, only_slot=filter_slot)

    def publish_clips(self, db, work, group, metadata, blobs, files, *, only_slot=None):
        """Each action/direction can be reviewed and adopted independently."""
        for clip in metadata.get("clips", []):
            frames = clip.get("frames", [])
            if not frames or not isinstance(clip.get("id"), str):
                continue
            slot = clip["id"]
            if only_slot and slot != only_slot:
                continue
            primary = frames[0]["file"]
            if primary not in blobs:
                raise WorkbenchError(422, "clip_frame_missing", "角色动作的预览帧缺失，未发布组。")
            prefix = primary.rsplit("/", 1)[0] + "/"
            selected = {name: digest for name, digest in blobs.items() if name.startswith(prefix)}
            selected["primary.png"] = blobs[primary]
            # Keep the explicit editable clip and the original source recipe.
            for name in ("recipe.json", "character.json"):
                if name in blobs:
                    selected[name] = blobs[name]
            selected.update({n: h for n, h in blobs.items() if n.startswith("source/")})
            clip_meta = {**clip, "media_kind": "sequence", "kind": "sequence", "primary_file": "primary.png",
                         "identity": metadata.get("identity"), "group_asset_id": group, "slot": slot,
                         "method": work["method"], "produced_by_work": work["id"]}
            previous = db.execute(
                """SELECT v.* FROM version_slots s JOIN versions v ON v.id=s.version_id
                   WHERE s.object_key=? AND s.slot=? ORDER BY v.created_at DESC,v.id DESC LIMIT 1""", (group, slot),
            ).fetchone()
            if previous:
                prev_meta = db.execute("SELECT detail,files FROM version_metadata WHERE version_id=?", (previous["id"],)).fetchone()
                old = json.loads(prev_meta["detail"])
                # References to a group recipe can evolve while this clip's
                # actual frames, timings and events remain byte-identical.
                old_files = json.loads(prev_meta["files"])
                if (all(old_files.get(name) == digest for name, digest in selected.items() if name.startswith(prefix))
                        and old.get("durations_ms") == clip_meta.get("durations_ms")
                        and old.get("frames") == clip_meta.get("frames")
                        and old.get("events") == clip_meta.get("events")
                        and old.get("anchor") == clip_meta.get("anchor")):
                    continue
                asset, parent = previous["asset_id"], previous["id"]
            else:
                asset, parent = new_id("asset"), None
                name = " › ".join(str(v) for v in (metadata.get("identity", "角色"), clip.get("action", slot), clip.get("direction")) if v)
                db.execute("INSERT INTO assets VALUES (?,?,?,?)", (asset, work["project_id"], name[:120], timestamp()))
            with open_png(files[primary]) as image:
                width, height = image.size
            version = new_id("version")
            db.execute("INSERT INTO versions VALUES (?,?,?,NULL,?,?,?,?,?)",
                       (version, asset, parent, width, height, blobs[primary], len(files[primary]), timestamp()))
            db.execute("INSERT INTO version_metadata VALUES (?,?,?,?)",
                       (version, "sequence", serialize(clip_meta), serialize(selected)))
            db.execute("INSERT INTO version_slots VALUES (?,?,?,?)",
                       (version, group, slot, serialize({"action": clip.get("action"), "direction": clip.get("direction")})))
            event(db, work["project_id"], "asset.version_ready", asset, version_id=version, slot=slot, work_id=work["id"])

    def run_image(self, row, params, inputs):
        config = self.connections.selected("image", row["connection_id"], row["connection_rev"])
        with self.ws.transaction() as db:
            request = db.execute(
                "SELECT * FROM external_requests WHERE work_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1", (row["id"],),
            ).fetchone()
        if request is None:
            raise WorkbenchError(409, "approval_missing", "没有找到对此次生成的明确批准。")
        if request["request_hash"] != self.proposal(row):
            raise WorkbenchError(409, "approval_changed", "当前参数已改变，旧批准不能用于这个请求。")
        receipt = json.loads(request["receipt"])
        if request["state"] == "completed" and receipt.get("response_blob"):
            response = json.loads(self.ws.read_blob(receipt["response_blob"]))
        else:
            if request["state"] != "prepared":
                raise WorkbenchError(409, "acceptance_unknown", "原请求尚待核对，没有再次提交。")
            self.require_provider_space(row["method"])
            body = {"model": config["model"], "prompt": params["prompt"], "n": 1,
                    "size": params.get("size", "1024x1024"),
                    "quality": params.get("quality", config["defaults"].get("quality", "medium")),
                    "background": params.get("background", "transparent"), "output_format": "png"}
            if row["method"] == "provider.edit@1":
                fields = {k: str(v) for k, v in body.items()}
                images = {"image[]": [("source.png", inputs["source"])]}
                purposes = ["图1是固定的修改起点；没有要求改变的对象与身份应保留。"]
                for ref in json.loads(row["refs"]):
                    role = ref["role"]
                    if role in ("mask", "source"):
                        continue
                    image = self.service.version_media(ref["version_id"])
                    images["image[]"].append(("reference-" + str(len(images["image[]"])) + ".png", image))
                    purposes.append(f"图{len(images['image[]'])}：{reference_label(ref)}；不要把其它特征带入修改起点。")
                if len(purposes) > 1:
                    fields["prompt"] += "\n" + "\n".join(purposes)
                if "mask" in inputs:
                    images["mask"] = [("mask.png", edit_mask(inputs["source"], inputs["mask"])
                                       if params.get("hard_preserve") else inputs["mask"])]
                payload, content_type = multipart(fields, images)
                path = "/images/edits"
            else:
                payload, content_type, path = body, "application/json", "/images/generations"
            with self.ws.transaction(write=True) as db:
                active = db.execute("SELECT 1 FROM work_orders WHERE id=? AND state='running' AND epoch=? AND attempt=?",
                                    (row["id"], row["epoch"], row["attempt"])).fetchone()
                if not active:
                    raise WorkbenchError(409, "work_stopped", "此工作已停止。")
                db.execute("UPDATE external_requests SET state='submitting',updated_at=? WHERE id=? AND state='prepared'",
                           (timestamp(), request["id"]))
            try:
                response = self.connections.http(config, "POST", path, payload, content_type=content_type)
            except WorkbenchError as exc:
                rejected = exc.code == "provider_rejected" and exc.details.get("http_status", 500) < 500
                with self.ws.transaction(write=True) as db:
                    db.execute("UPDATE external_requests SET state=?,updated_at=? WHERE id=?",
                               ("rejected" if rejected else "acceptance_unknown", timestamp(), request["id"]))
                    if rejected:
                        db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-1) WHERE project_id=?", (row["project_id"],))
                raise
            with self.ws.media_guard:
                response_blob = self.ws.put_blob(serialize(response).encode())
                with self.ws.transaction(write=True) as db:
                    db.execute("UPDATE external_requests SET state='completed',receipt=?,provider_id=?,updated_at=? WHERE id=?",
                               (serialize({"response_blob": response_blob, "usage": response.get("usage", {})}),
                                response.get("id"), timestamp(), request["id"]))
                    db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-1),settled=settled+1 WHERE project_id=?",
                               (row["project_id"],))
        result = response.get("data", [])
        if not result or not isinstance(result[0], dict):
            raise WorkbenchError(502, "image_result_missing", "请求已完成，但没有返回可用图像。原回执已保留。")
        if result[0].get("b64_json"):
            try:
                data = base64.b64decode(result[0]["b64_json"], validate=True)
            except ValueError:
                raise WorkbenchError(502, "image_decode_failed", "图像编码无效，原回执保留。") from None
        elif result[0].get("url"):
            url = result[0]["url"]
            parsed = urlsplit(url)
            if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname == "127.0.0.1"):
                raise WorkbenchError(502, "image_url_invalid", "图像下载地址无效。")
            with build_opener(NoRedirect()).open(Request(url), timeout=60) as remote:
                data = remote.read(32_000_001)
        else:
            raise WorkbenchError(502, "image_result_missing", "模型没有返回图像文件。")
        # Normalize a provider's actual decoded image to PNG without claiming
        # alpha, reference fidelity, or artistic approval from HTTP success.
        with Image.open(BytesIO(data)) as image, BytesIO() as output:
            image.load()
            if image.width * image.height > 24_000_000:
                raise WorkbenchError(413, "image_too_large", "生成图像超过本地解码上限。")
            image.convert("RGBA").save(output, format="PNG")
            rendered = output.getvalue()
            actual_size, alpha_range = list(image.size), image.convert("RGBA").getchannel("A").getextrema()
        if row["method"] == "provider.edit@1" and params.get("hard_preserve") and "mask" in inputs:
            from .pipeline_media import execute
            result = execute("local.masked_composite@1", {"source": inputs["source"], "edited": rendered, "mask": inputs["mask"]}, {})
            rendered = result.files.get("primary.png", next(iter(result.files.values())))
        self.connections.mark_verified(config, "reference_image_edit" if row["base_version_id"] else "image_generation")
        files = {"primary.png": rendered, "provider-output.bin": data,
                 "recipe.json": serialize({"method": row["method"], "params": params, "refs": json.loads(row["refs"])}).encode()}
        metadata = {
            "media_kind": "image", "connection_id": config["id"], "connection_rev": config["config_version"],
            "model": config["model"], "method": row["method"], "artistic_review": "pending",
            "reference_inputs": [{"version_id": row["base_version_id"], "role": "source"}] + json.loads(row["refs"])
                if row["base_version_id"] else json.loads(row["refs"]),
            "reference_fidelity": "requires_review" if row["base_version_id"] else "not_applicable",
            "technical": {
                "actual_size": actual_size, "requested_size": params.get("size", "1024x1024"),
                "size_matches_request": params.get("size", "1024x1024") == "x".join(map(str, actual_size)),
                "alpha_range": list(alpha_range), "has_transparency": alpha_range[0] < 255,
                "hard_preserve": bool(params.get("hard_preserve") and "mask" in inputs),
            },
        }
        if action := params.get("action_sheet"):
            from .action_sheet import sequence_candidate
            try:
                sequence = sequence_candidate(rendered, action["fps"])
            except WorkbenchError as exc:
                metadata["action_sheet"] = {"state": "needs_layout_review", "message": str(exc)}
            else:
                files.update(sequence.files)
                metadata.update(sequence.metadata, media_kind="sequence")
                metadata["action_sheet"]["state"] = "playable"
        return files, metadata

    def recover(self):
        with self.ws.transaction(write=True) as db:
            rows = db.execute("SELECT * FROM work_orders WHERE state='running' AND method!=?", (CROP_METHOD,)).fetchall()
            for row in rows:
                if row["method"] in PROVIDER_METHODS:
                    request = db.execute("SELECT state,provider_id FROM external_requests WHERE work_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1",
                                         (row["id"],)).fetchone()
                    state = "acceptance_unknown"
                    if request and (request["state"] in ("prepared", "completed") or (
                        row["method"] == "provider.video@1" and request["provider_id"] and request["state"] != "rejected"
                    )):
                        state = "queued"
                else:
                    state = "queued"
                db.execute("UPDATE work_orders SET state=?,epoch=epoch+1,updated_at=? WHERE id=?", (state, timestamp(), row["id"]))


def edit_mask(source, mask):
    from PIL import ImageChops, ImageOps
    with open_png(source) as base, open_png(mask) as raw, BytesIO() as output:
        r, g, b, a = raw.convert("RGBA").split()
        if raw.size != base.size or a.getextrema() != (255, 255) or any(
            ImageChops.difference(r, channel).getbbox() for channel in (g, b)
        ):
            raise WorkbenchError(422, "edit_mask_invalid", "硬保留蒙版必须与底图等大并使用不透明灰度：黑色保持，白色可写。")
        encoded = Image.new("RGBA", raw.size)
        encoded.putalpha(ImageOps.invert(r))
        encoded.save(output, format="PNG")
        return output.getvalue()


def multipart(fields, files):
    boundary = "ArtBoundary" + uuid4().hex
    chunks = []
    for name, value in fields.items():
        chunks.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n").encode())
    for name, values in files.items():
        for filename, data in values:
            chunks.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
                           "Content-Type: image/png\r\n\r\n").encode() + data + b"\r\n")
    chunks.append((f"--{boundary}--\r\n").encode())
    return b"".join(chunks), "multipart/form-data; boundary=" + boundary


class ProductionWorker:
    def __init__(self, service):
        self.production = Production(service)
        self.stop = Event()
        self.thread = Thread(target=self.run, name="art-production", daemon=True)

    def __enter__(self):
        self.production.recover()
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join()

    def run(self):
        while not self.stop.is_set():
            try:
                row = self.production.claim()
                if row:
                    self.production.run(row)
                    continue
            except Exception:
                log.exception("Production scheduler failed")
            self.stop.wait(.3)
