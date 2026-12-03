"""Project context, immutable message branches and durable Agent turns."""
from __future__ import annotations

import json

from .connections import Connections
from .errors import WorkbenchError
from .model_selection import lookup, selection, update_choices
from .references import RANGE_KEYS, freeze_reference, purpose_of, reference_shape
from .service import label, text_value, project_for, public_version, version_for
from .workspace import event, new_id, serialize, timestamp


def conversation_for(db, identifier):
    row = db.execute("SELECT * FROM conversations WHERE id=?", (identifier,)).fetchone()
    if row is None:
        raise WorkbenchError(404, "conversation_not_found", "没有找到该会话。")
    return dict(row)


class Collaboration:
    def __init__(self, service):
        self.service = service
        self.ws = service.workspace

    def conversations(self, project):
        with self.ws.transaction() as db:
            project_for(db, project)
            return {"conversations": [dict(row) for row in db.execute(
                "SELECT * FROM conversations WHERE project_id=? ORDER BY updated_at DESC,id", (project,),
            )]}

    def create(self, key, project, title):
        title = label(title, "会话名称", 80)

        def apply(db):
            project_for(db, project)
            identifier, now = new_id("conversation"), timestamp()
            db.execute("INSERT INTO conversations VALUES (?,?,?,NULL,?,?)", (identifier, project, title, now, now))
            event(db, project, "conversation.created", identifier)
            return conversation_for(db, identifier)
        return self.ws.command(f"{project}.conversation.create", key, {"title": title}, apply)

    def read(self, identifier):
        from .plans import read_plans
        with self.ws.transaction() as db:
            conversation = conversation_for(db, identifier)
            messages = [
                {**dict(row), "refs": json.loads(row["refs"])}
                for row in db.execute("SELECT * FROM messages WHERE conversation_id=? ORDER BY created_at,id", (identifier,))
            ]
            plans = read_plans(db, identifier)
            turns = [{**{key: row[key] for key in (
                "id", "mode", "state", "error", "created_at", "updated_at", "assistant_id", "queue_rank", "message_id",
            )}, "models": json.loads(row["context"]).get("models"), "plan": plans.get(row["id"])}
                for row in db.execute("SELECT * FROM chat_turns WHERE conversation_id=? ORDER BY queue_rank,created_at,id", (identifier,))]
            for turn in turns:
                if turn["error"]:
                    try:
                        turn["error"] = json.loads(turn["error"])
                    except ValueError:
                        turn["error"] = {"message": "本轮未完成，请查看制作记录。"}
                unknown = db.execute("SELECT 1 FROM external_requests WHERE turn_id=? AND state IN ('submitting','acceptance_unknown')",
                                     (turn["id"],)).fetchone()
                turn["recovery"] = {"can_resume": not unknown and turn["state"] in ("blocked", "interrupted", "stopped", "failed")
                                    and (turn.get("error") or {}).get("code") not in (
                                        "invalid_model_tool_calls", "tool_contract_invalid", "agent_no_progress", "repair_plan_required"),
                                    "reason": "request_unconfirmed" if unknown else "invalid_reply"
                                    if (turn.get("error") or {}).get("code") in (
                                        "invalid_model_tool_calls", "tool_contract_invalid", "agent_no_progress", "repair_plan_required") else None}
            from .task_context import activities
            tasks, associations = activities(db, identifier, messages, turns)
            for turn in turns:
                turn["activity_id"] = associations.get(turn["id"])
            return {**conversation, "messages": messages, "turns": turns,
                    "activities": tasks,
                    "settings_rev": selection(db, conversation["project_id"], identifier)["settings_rev"]}

    def settings(self, identifier, *, project_level=False):
        with self.ws.transaction() as db:
            if project_level:
                project_for(db, identifier)
                return selection(db, identifier)
            return selection(db, conversation_for(db, identifier)["project_id"], identifier)

    def set_settings(self, key, identifier, body, *, project_level=False):
        return update_choices(self.ws, key, identifier, body, project_level=project_level)

    def send(self, key, identifier, body):
        text = text_value(body.get("text"), "消息", 24_000)
        parent = body.get("parent_id")
        refs = body.get("refs", [])
        mode = body.get("mode", "discuss")
        entry = body.get("entry_action")
        target = body.get("target_turn_id")
        if entry is not None:
            if entry not in ("send", "steer", "queue") or "mode" in body:
                raise WorkbenchError(422, "invalid_message", "发送方式无效。")
            mode = "auto" if entry == "send" else entry
            if mode in ("steer", "queue") and not isinstance(target, str):
                raise WorkbenchError(422, "target_required", "请选择要关联的工作。")
        if (mode not in (("discuss", "execute", "steer", "queue", "auto") if entry else
                         ("discuss", "execute", "steer", "queue"))
                or not isinstance(refs, list) or len(refs) > 12):
            raise WorkbenchError(422, "invalid_message", "发送方式或引用数量无效。")
        shaped = [reference_shape(ref) for ref in refs]

        def apply(db):
            conv = conversation_for(db, identifier)
            effective_parent = parent if "parent_id" in body else conv["head_id"]
            models = selection(db, conv["project_id"], identifier, body.get("model_overrides"))
            if "settings_rev" in body and (type(body["settings_rev"]) is not int or body["settings_rev"] != models["settings_rev"]):
                raise WorkbenchError(409, "settings_changed", "模型选择已变化；请重新读取设置，草稿仍保留。", current=models)
            assistant = models["resolved"]["assistant"]
            has_model = assistant["state"] == "configured"
            if effective_parent is not None:
                row = db.execute("SELECT conversation_id FROM messages WHERE id=?", (effective_parent,)).fetchone()
                if row is None or row["conversation_id"] != identifier:
                    raise WorkbenchError(409, "message_scope_mismatch", "分支起点不在当前会话中。")
            frozen_refs = [freeze_reference(db, conv["project_id"], ref) for ref in shaped]
            message, turn, now = new_id("message"), new_id("turn"), timestamp()
            spec = db.execute("SELECT rev,text FROM project_specs WHERE project_id=? ORDER BY rev DESC LIMIT 1",
                              (conv["project_id"],)).fetchone()
            active_rows = db.execute(
                "SELECT id FROM chat_turns WHERE conversation_id=? AND state IN ('running','waiting_work','waiting_decision') AND mode!='discuss' ORDER BY created_at",
                (identifier,),
            ).fetchall()
            active = next((row for row in active_rows if row["id"] == target), None) if target else (
                active_rows[0] if len(active_rows) == 1 else None)
            if (mode == "steer" or (entry == "queue" and target)) and not active:
                raise WorkbenchError(409, "steer_target_required", "请选择当前会话中要补充的在途制作。")
            state = "received" if mode == "steer" and active else ("queued" if has_model else "blocked")
            context = {"project_id": conv["project_id"], "spec": dict(spec) if spec else {"rev": 0, "text": ""},
                       "refs": frozen_refs, "active_turn_id": active["id"] if active and mode in ("steer", "queue") else None,
                       "models": models["resolved"], "settings_rev": models["settings_rev"], "branch_parent_id": effective_parent,
                       **({"entry_action": entry} if entry else {})}
            from .task_context import current, can_continue
            task = current(db, identifier, effective_parent, body.get("task_id"))
            if body.get("task_id") and (not task or body.get("task_rev") != task["rev"]):
                raise WorkbenchError(409, "task_changed", "这项制作已更新，请查看当前成果和下一步。消息草稿保留。")
            if task:
                context["task"] = task
                from .plans import may_propose
                context["continues_task"] = mode == "auto" and (can_continue(text, task)
                    or bool(body.get("task_id") and may_propose(text)))
            db.execute("INSERT INTO messages VALUES (?,?,?,?,?,'complete',?,?,?)",
                       (message, identifier, effective_parent, "user", text, serialize(frozen_refs), turn, now))
            db.execute(
                """INSERT INTO chat_turns (id,conversation_id,message_id,mode,state,error,connection_id,connection_rev,
                   context,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (turn, identifier, message, mode, state,
                 serialize({"code": "model_disabled" if assistant["state"] == "disabled" else "connection_missing",
                            "message": "消息已保存；助手已关闭。启用后可以继续。"
                            if assistant["state"] == "disabled" else "消息已保存。请配置对话连接后继续。"})
                 if state == "blocked" else None,
                 assistant.get("connection_id"), assistant.get("connection_rev"),
                 serialize(context), now, now),
            )
            db.execute("UPDATE conversations SET head_id=?,updated_at=? WHERE id=?", (message, now, identifier))
            if conv["title"] in ("新的美术讨论", "新对话") and not db.execute(
                "SELECT 1 FROM messages WHERE conversation_id=? AND id!=?", (identifier, message),
            ).fetchone():
                db.execute("UPDATE conversations SET title=? WHERE id=?", (text[:32], identifier))
            event(db, conv["project_id"], "message.accepted", message, turn_id=turn, mode=mode, state=state)
            return {"message_id": message, "turn_id": turn, "mode": mode, "state": state,
                    "target_turn_id": context["active_turn_id"], "models": models["resolved"],
                    "settings_rev": models["settings_rev"]}
        return self.ws.command(f"{identifier}.send", key,
                               {"text": text, "parent_id": parent, "refs": refs, "mode": mode, "target_turn_id": target,
                                **{k: body[k] for k in ("entry_action", "settings_rev", "model_overrides", "task_id", "task_rev") if k in body}}, apply)

    def queue(self, key, identifier, body):
        action = body.get("action")
        if action not in ("edit", "move", "cancel"):
            raise WorkbenchError(422, "invalid_queue_action", "无法识别待处理项的操作。")
        def apply(db):
            turn = db.execute("SELECT * FROM chat_turns WHERE id=?", (identifier,)).fetchone()
            if not turn or turn["state"] not in ("queued", "blocked"):
                raise WorkbenchError(409, "queue_item_started", "此项已开始或结束，请读取当前状态后操作。")
            if action == "cancel":
                db.execute("UPDATE chat_turns SET state='stopped',epoch=epoch+1,updated_at=? WHERE id=?", (timestamp(), identifier))
                state = "stopped"
            elif action == "edit":
                text = text_value(body.get("text"), "下一项内容", 24_000)
                old = db.execute("SELECT * FROM messages WHERE id=?", (turn["message_id"],)).fetchone()
                message = new_id("message")
                db.execute("UPDATE messages SET state='superseded' WHERE id=?", (old["id"],))
                db.execute("INSERT INTO messages VALUES (?,?,?,?,?,'complete',?,?,?)",
                           (message, old["conversation_id"], old["parent_id"], "user", text, old["refs"], identifier, timestamp()))
                db.execute("UPDATE chat_turns SET message_id=?,updated_at=? WHERE id=?", (message, timestamp(), identifier))
                db.execute("UPDATE conversations SET head_id=? WHERE id=? AND head_id=?",
                           (message, old["conversation_id"], old["id"]))
                state = turn["state"]
            else:
                items = db.execute(
                    "SELECT id FROM chat_turns WHERE conversation_id=? AND state IN ('queued','blocked') ORDER BY queue_rank,created_at,id",
                    (turn["conversation_id"],),
                ).fetchall()
                ordered = [r["id"] for r in items if r["id"] != identifier]
                position = body.get("position")
                if type(position) is not int or not 0 <= position <= len(ordered):
                    raise WorkbenchError(422, "invalid_queue_position", "待处理项位置已变化，请重新读取。")
                ordered.insert(position, identifier)
                for rank, item in enumerate(ordered):
                    db.execute("UPDATE chat_turns SET queue_rank=? WHERE id=?", (rank - len(ordered), item))
                state = turn["state"]
            return {"id": identifier, "state": state, "action": action}
        return self.ws.command(f"{identifier}.queue", key, body, apply)

    def control(self, key, identifier, action):
        if action not in ("stop", "resume"):
            raise WorkbenchError(422, "invalid_control", "请选择停止或继续。")
        def apply(db):
            turn = db.execute("SELECT * FROM chat_turns WHERE id=?", (identifier,)).fetchone()
            if turn is None:
                raise WorkbenchError(404, "turn_not_found", "没有找到该轮对话。")
            if action == "stop":
                state = "stopped" if turn["state"] in ("running", "queued", "received", "blocked", "interrupted",
                                                      "waiting_work", "waiting_decision") else turn["state"]
                db.execute("UPDATE chat_turns SET state=?,epoch=epoch+1,updated_at=? WHERE id=?",
                           (state, timestamp(), identifier))
                if turn["assistant_id"] and state == "stopped":
                    db.execute("UPDATE messages SET state='interrupted' WHERE id=?", (turn["assistant_id"],))
                if state == "stopped":
                    works = db.execute("""SELECT * FROM work_orders WHERE origin_turn=?
                        AND state NOT IN ('ready','failed','stopped')""", (identifier,)).fetchall()
                    for work in works:
                        db.execute("UPDATE work_orders SET state='stopped',epoch=epoch+1,updated_at=? WHERE id=?",
                                   (timestamp(), work["id"]))
                        unused = db.execute("SELECT id FROM external_requests WHERE work_id=? AND state='prepared'",
                                            (work["id"],)).fetchall()
                        for request in unused:
                            db.execute("UPDATE external_requests SET state='cancelled',updated_at=? WHERE id=?", (timestamp(), request["id"]))
                            db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-1) WHERE project_id=?", (work["project_id"],))
                        event(db, work["project_id"], "work.stopped", work["id"], turn_id=identifier,
                              remote_may_be_processing=work["state"] in ("running", "acceptance_unknown") and bool(work["connection_id"]))
                    db.execute("UPDATE art_plans SET state='stopped',updated_at=? WHERE turn_id=? AND state!='completed'",
                               (timestamp(), identifier))
            else:
                if db.execute("SELECT 1 FROM external_requests WHERE turn_id=? AND state IN ('submitting','acceptance_unknown')",
                              (identifier,)).fetchone():
                    raise WorkbenchError(409, "acceptance_unknown", "原模型请求尚待核对，未自动重发。可明确发送一条新消息继续。")
                if turn["state"] not in ("blocked", "interrupted", "stopped", "failed"):
                    raise WorkbenchError(409, "turn_not_resumable", "这轮对话当前不需要恢复。")
                context = json.loads(turn["context"])
                rebound = False
                if turn["connection_id"]:
                    try:
                        config = lookup(db, "assistant", turn["connection_id"], turn["connection_rev"])
                    except WorkbenchError:
                        raise WorkbenchError(409, "connection_mapping_required",
                                             "原连接尚未在此工作区接续。已有结果可读，可用当前连接发起新消息。") from None
                else:
                    resolved = selection(db, context["project_id"], turn["conversation_id"])["resolved"]["assistant"]
                    if resolved["state"] != "configured":
                        raise WorkbenchError(409, "connection_missing", "请启用并配置对话连接后再继续。")
                    config = lookup(db, "assistant", resolved["connection_id"], resolved["connection_rev"])
                    context.setdefault("models", {})["assistant"] = resolved
                    context["assistant_bound_by"] = key
                    rebound = True
                    event(db, context["project_id"], "turn.model_bound", identifier,
                          connection_id=config["id"], connection_rev=config["config_version"])
                error = json.loads(turn["error"]) if turn["error"] else {}
                if error.get("code") == "context_budget_exceeded":
                    current = db.execute("""SELECT v.config,c.config_version FROM connections c JOIN connection_versions v
                        ON v.connection_id=c.id AND v.rev=c.config_version WHERE c.id=?""", (config["id"],)).fetchone()
                    if current:
                        latest = json.loads(current["config"])
                        if all(latest.get(k) == config.get(k) for k in ("kind", "base_url", "model", "protocol")):
                            from .token_budget import validate_budget
                            settings = {k: latest["defaults"].get(k) for k in ("context_tokens", "output_tokens")}
                            validate_budget(settings)
                            binding = {"settings": settings, "connection_id": config["id"],
                                       "connection_rev": current["config_version"], "confirmed_by": key}
                            context["budget_override"] = binding
                            event(db, context["project_id"], "turn.budget_bound", identifier, **binding)
                state = "queued"
                db.execute(
                    """UPDATE chat_turns SET state='queued',error=NULL,connection_id=?,connection_rev=?,epoch=epoch+1,
                       context=?,updated_at=? WHERE id=?""", (config["id"], config["config_version"], serialize(context), timestamp(), identifier),
                )
                return {"id": identifier, "state": state, "connection_id": config["id"],
                        "connection_rev": config["config_version"], "bound": rebound}
            return {"id": identifier, "state": state}
        return self.ws.command(f"{identifier}.control", key, {"action": action}, apply)

    def references(self, project):
        with self.ws.transaction() as db:
            project_for(db, project)
            references = [{
                **{k: row[k] for k in row.keys() if k != "scope"}, **json.loads(row["scope"]),
                "purpose_id": purpose_of(row["purpose"], legacy=True),
                "media_url": f"/api/v2/versions/{row['version_id']}/media",
            } for row in db.execute(
                """SELECT r.*,a.name AS asset_name,a.id AS asset_id,v.blob AS sha256,v.width,v.height FROM reference_items r
                   JOIN versions v ON v.id=r.version_id JOIN assets a ON a.id=v.asset_id
                   WHERE r.project_id=? AND a.project_id=r.project_id AND r.retired_at IS NULL ORDER BY r.created_at DESC""", (project,),
            )]
            spec = db.execute("SELECT rev,text FROM project_specs WHERE project_id=? ORDER BY rev DESC LIMIT 1",
                              (project,)).fetchone()
        return {"references": references, "spec": dict(spec) if spec else {"rev": 0, "text": ""},
                "methods": self.service.methods(project)}

    def add_reference(self, key, project, version, purpose, note="", *, scope=None):
        purpose, note = label(purpose, "参考用途", 30), str(note or "")[:8000]
        if scope is not None and (not isinstance(scope, dict) or set(scope) - RANGE_KEYS):
            raise WorkbenchError(422, "invalid_reference", "参考范围无效。")
        ref = reference_shape({"version_id": version, "purpose": purpose, **(scope or {})})

        def apply(db):
            frozen = freeze_reference(db, project, ref)
            identifier = new_id("reference")
            db.execute("""INSERT INTO reference_items(id,project_id,version_id,purpose,note,created_at,scope)
                          VALUES (?,?,?,?,?,?,?)""",
                       (identifier, project, version, purpose, note, timestamp(), serialize(scope or {})))
            event(db, project, "reference.added", identifier, version_id=version)
            return {**frozen, "id": identifier, "purpose": purpose, "purpose_id": frozen["purpose"], "note": note}
        return self.ws.command(f"{project}.reference.add", key,
                               {"version_id": version, "purpose": purpose, "note": note,
                                **({"scope": scope} if scope else {})}, apply)

    def publish_spec(self, key, project, text, expected):
        text = text_value(text, "项目约定", 24000)

        def apply(db):
            project_for(db, project)
            current = db.execute("SELECT COALESCE(MAX(rev),0) FROM project_specs WHERE project_id=?", (project,)).fetchone()[0]
            if current != expected:
                raise WorkbenchError(409, "spec_changed", "项目约定已更新。请重新读取再发布。", current_rev=current)
            db.execute("INSERT INTO project_specs VALUES (?,?,?,?)", (project, current + 1, text, timestamp()))
            event(db, project, "spec.published", project, rev=current + 1)
            return {"rev": current + 1, "text": text}
        return self.ws.command(f"{project}.spec.publish", key, {"text": text, "expected_rev": expected}, apply)

    def update_reference(self, key, project, identifier, body):
        def apply(db):
            row = db.execute("SELECT * FROM reference_items WHERE id=? AND project_id=? AND retired_at IS NULL", (identifier,project)).fetchone()
            if row is None:
                raise WorkbenchError(404,'reference_not_found','这项参考用途已变更，请刷新后再操作。')
            if body.get('action')=='remove':
                db.execute("UPDATE reference_items SET retired_at=? WHERE id=?", (timestamp(),identifier))
                event(db,project,'reference.removed',identifier,version_id=row['version_id'])
                return {'id':identifier,'removed':True}
            purpose = label(body.get('purpose',row['purpose']), '参考用途', 30)
            note = body.get('note',row['note'])
            if note:
                note = text_value(note,'参考说明',8000)
            if not isinstance(note,str):
                raise WorkbenchError(422,'invalid_reference_note','请填写简短的参考说明。')
            scope = body.get('scope',json.loads(row['scope']))
            if not isinstance(scope,dict) or set(scope)-RANGE_KEYS:
                raise WorkbenchError(422,'invalid_reference','参考范围无效。')
            freeze_reference(db,project,reference_shape({'version_id':row['version_id'],'purpose':purpose,**scope}))
            db.execute("UPDATE reference_items SET purpose=?,note=?,scope=? WHERE id=?", (purpose,note,serialize(scope),identifier))
            event(db,project,'reference.updated',identifier,version_id=row['version_id'])
            return {'id':identifier,'purpose':purpose,'note':note,**scope}
        return self.ws.command(f'{project}.reference.{identifier}',key,body,apply)

    def search(self, project, query):
        query = str(query).strip()[:100]
        if not query:
            return {"assets": [], "messages": [], "references": [], "work": []}
        term = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        snapshot = self.service.workbench(project)
        with self.ws.transaction() as db:
            messages = [dict(row) for row in db.execute(
                """SELECT m.id,m.conversation_id,m.role,m.text FROM messages m
                   JOIN conversations c ON c.id=m.conversation_id WHERE c.project_id=? AND m.text LIKE ? ESCAPE '\\'
                   ORDER BY m.created_at DESC LIMIT 100""", (project, term),
            )]
        return {"assets": [a for a in snapshot["assets"] if query.casefold() in a["name"].casefold()],
                "messages": messages,
                "references": [r for r in self.references(project)["references"] if query.casefold() in
                               (r["note"] + r["asset_name"] + r["purpose"]).casefold()],
                "work": [w for w in snapshot["work"] if query.casefold() in serialize(w).casefold()]}
