"""Translate a proposed action into a frozen plan and a shared work receipt."""
from __future__ import annotations

import json
import re
import unicodedata

from .errors import WorkbenchError
from .media import CROP_METHOD, crop_rect
from .model_selection import frozen_config
from .service import version_for
from .workspace import event, new_id, serialize, sha, timestamp

READ_ONLY = re.compile(r"只(?:给|提|想听|要|做)?(?:意见|建议|讨论|规划|分析|评价|看)|先(?:只|不要|不必|别)|"
                       r"不(?:要|用|许)(?:做|裁|生成|重绘|提交|派发|加工)|仅(?:讨论|规划)|"
                       r"\b(?:only (?:discuss|plan|advise|review)|do not (?:make|crop|generate|submit))\b", re.I)
ACTION = re.compile(r"裁切|裁剪|缩放|去底|抽帧|合成|做出|做(?:一|个)|制作|生成|导出|修复|返工|只修|重做|改颜色|改速|调色|帧时长|"
                    r"\b(?:crop|resize|generate|retime|edit|export|produce)\b", re.I)
REQUEST = re.compile(r"请|帮我|给我|用这|只修|只改|把.+|需要.+|现在|候选|完成|^(?:做|制作|生成|导出|画)[一两三四五六七八九十0-9个张份组]+|\bplease\b", re.I)
QUESTION = re.compile(r"怎么|如何|要不要|是否应该|能不能考虑|什么意见|什么建议|\bhow (?:would|do|can|should)\b", re.I)
COMPLEX = re.compile(r"或者|还是|另外|同时|然后|后再|之前|保持(?:完整|全图|所有像素)|裁(?:切|剪).+不裁", re.I)
XY = re.compile(r"(?:左\s*(?:侧\s*)?|\bx\s*[:=]?\s*)(\d+)\D{0,14}(?:上\s*(?:方\s*)?|\by\s*[:=]?\s*)(\d+)", re.I)
SIZE = re.compile(r"(\d+)\s*[x×*]\s*(\d+)", re.I)
FRAMES = re.compile(r"第?\s*(\d+)\s*[-–—至到]\s*(\d+)\s*帧")


def user_request(text):
    # Quoted history is available to the model, but it never grants permission.
    cleaned = "\n".join(line for line in unicodedata.normalize("NFKC", text).splitlines()
                        if not line.lstrip().startswith((">", "```")))
    return cleaned.strip()


def may_propose(text):
    text = user_request(text)
    return bool(ACTION.search(text) and REQUEST.search(text) and not READ_ONLY.search(text) and not QUESTION.search(text))


def continuation(db, turn, context, text):
    from .task_context import current, can_continue
    frozen = context.get("task")
    if not frozen or not context.get("continues_task") or not (can_continue(text, frozen) or may_propose(text)):
        return None
    task = current(db, turn["conversation_id"], context.get("branch_parent_id"), frozen["id"])
    if not task or task["rev"] != frozen["rev"] or task["proposal_hash"] != frozen["proposal_hash"]:
        raise WorkbenchError(409, "task_changed", "制作已更新，请查看最新成果后继续。")
    if any(w["state"] in ("queued", "running", "waiting_approval", "acceptance_unknown") for w in task["works"]):
        raise WorkbenchError(409, "task_in_progress", "已有步骤正在制作或等待决定，请先处理原步骤，不再重复制作。")
    from .task_context import decision
    pending = decision(db, task)
    if task["state"] == "blocked" and pending and pending["kind"] == "canvas" and pending.get("requires_choice", True):
        raise WorkbenchError(409, "task_decision_required", "先在制作卡选择等比适配或沿用当前画幅，再继续后续动画。", decision=pending)
    return task


def task_detail(db, turn, args, context, task, params, method):
    from .naming import title_value, artifact_title
    from .task_context import brief
    deliverables = args.get("deliverables", task.get("deliverables", []) if task else [])
    if (not isinstance(deliverables, list) or len(deliverables) > 24 or any(not isinstance(d, dict)
            or set(d) - {"label", "kind"} or not isinstance(d.get("label"), str)
            or not 1 <= len(d["label"].strip()) <= 60 or d.get("kind") not in ("image", "sequence", "video", "character", "map", "ui", "effect", "package")
            for d in deliverables)):
        raise WorkbenchError(422, "invalid_deliverables", "请用短名称和媒体类型列出实际交付内容。")
    if task:
        declared = {d["label"]: d for d in deliverables}
        for original in task.get("deliverables", []):
            if original["label"] in declared and declared[original["label"]]["kind"] != original["kind"]:
                raise WorkbenchError(409, "deliverable_kind_changed", "原目标的交付类型不能在续作中悄悄替换。")
            declared[original["label"]] = original
        deliverables = list(declared.values())
    source = brief(db, turn)
    current_text = db.execute("SELECT text FROM messages WHERE id=?", (turn["message_id"],)).fetchone()[0]
    specific = not task and len(current_text) > 14 and may_propose(current_text)
    requirements = ([{"message_id": turn["message_id"], "text": current_text}] if specific else source["requirements"])
    original = "\n".join(r["text"] for r in requirements)
    if not deliverables and "动画" in original:
        deliverables = [{"label": label, "kind": "sequence"} for label in ("行走", "跳跃", "攻击") if label in original]
    return {"title": title_value(args.get("title")) or (task["title"] if task else artifact_title(method, params)),
            "objective": task["objective"] if task else current_text if specific else source["objective"],
            "requirements": requirements,
            "deliverables": deliverables,
            **({"root_plan_id": task["root_id"], "continues_plan_id": task["id"]} if task else {})}


def check_outputs(steps, detail):
    from .naming import title_value
    expected = {d["label"] for d in detail["deliverables"]}
    for step in steps:
        title_value(step.get("output_name"))
        produces = step.get("produces", [])
        if (not isinstance(produces, list) or len(produces) > 24
                or any(not isinstance(s, str) or s not in expected for s in produces) or len(set(produces)) != len(produces)):
            raise WorkbenchError(422, "invalid_output_binding", "步骤产物须对应已列出的交付内容。")


def close_prior_wait(db, task):
    if task:
        db.execute("UPDATE chat_turns SET state='completed',updated_at=? WHERE id=? AND state='waiting_decision'",
                   (timestamp(), task["turn_id"]))


def exact_crop(text, refs, base, params):
    text = user_request(text)
    positions, sizes = XY.findall(text), SIZE.findall(text)
    if COMPLEX.search(text) or len(positions) != 1 or len(sizes) != 1 or not re.search(r"裁(?:切|剪)|\bcrop\b", text, re.I):
        return False
    if len({r["version_id"] for r in refs}) > 1 or any(r.get("purpose") == "preserve" for r in refs):
        return False
    if not refs and base not in text:
        return False
    x, y, w, h = map(int, (*positions[0], *sizes[0]))
    return params == {"x": x, "y": y, "width": w, "height": h}


def read_plan(db, row):
    result = {**{k: row[k] for k in ("id", "rev", "state", "proposal_hash", "message_id", "turn_id")},
              **json.loads(row["detail"])}
    result["steps"] = [{**json.loads(step["detail"]), **{k: step[k] for k in ("step_id", "state", "work_id")}}
                       for step in db.execute("SELECT * FROM art_plan_steps WHERE plan_id=? AND plan_rev=? ORDER BY position",
                                              (row["id"], row["rev"]))]
    return result


def read_plans(db, conversation):
    return {row["turn_id"]: read_plan(db, row) for row in db.execute("""
        SELECT p.* FROM art_plans p JOIN chat_turns t ON t.id=p.turn_id WHERE t.conversation_id=?
        AND p.rev=(SELECT MAX(q.rev) FROM art_plans q WHERE q.id=p.id)
        """, (conversation,)).fetchall()}


def guarded_step(db, link):
    """Check exact frozen plan and source turn inside the work insert transaction."""
    if not link:
        return None
    row = db.execute("""
        SELECT p.*,s.state AS step_state,s.work_id,s.detail AS step_detail,t.state AS turn_state
        FROM art_plan_steps s JOIN art_plans p ON p.id=s.plan_id AND p.rev=s.plan_rev
        JOIN chat_turns t ON t.id=p.turn_id
        WHERE s.plan_id=? AND s.plan_rev=? AND s.step_id=?""",
        (link["plan_id"], link["plan_rev"], link["step_id"])).fetchone()
    if (not row or row["proposal_hash"] != link["proposal_hash"] or row["state"] not in ("authorized", "running")
            or row["step_state"] != "pending" or row["turn_state"] in ("stopped", "interrupted")):
        raise WorkbenchError(409, "plan_changed", "计划步骤已停止、改动或处理，请读取当前回执。")
    return row


def bind_step(db, link, work):
    if not link:
        return
    db.execute("UPDATE art_plan_steps SET work_id=?,state='submitted' WHERE plan_id=? AND plan_rev=? AND step_id=?",
               (work, link["plan_id"], link["plan_rev"], link["step_id"]))
    db.execute("UPDATE art_plans SET state='running',updated_at=? WHERE id=? AND rev=?",
               (timestamp(), link["plan_id"], link["plan_rev"]))
    from .work_results import register_wait
    register_wait(db, link["plan_id"], link["plan_rev"], link["step_id"], work)


class Plans:
    def __init__(self, service):
        self.service, self.ws = service, service.workspace

    def propose(self, turn, args, key):
        from .production import PROVIDER_METHODS
        context = json.loads(turn["context"])
        project = context["project_id"]
        method = args["method"]
        from .method_packs import MethodPacks
        selected_pack = MethodPacks(self.service).selected(project, method)
        found = next((item for item in self.service.methods() if item["id"] == method), None)
        if not found:
            raise WorkbenchError(422, "method_unavailable", "请从已接入的方法中选择。")
        base = args.get("base_version_id")
        params = args["params"]
        if set(params) & {"connection_id", "api_key", "command", "base_url"} or len(serialize(params)) > 32_000:
            raise WorkbenchError(422, "invalid_parameters", "计划不能修改模型连接或使用超长配方。")

        def apply(db):
            source = db.execute("""
                SELECT t.state,t.epoch,t.attempt,m.text FROM chat_turns t JOIN messages m ON m.id=t.message_id
                WHERE t.id=? AND t.message_id=?""", (turn["id"], turn["message_id"])).fetchone()
            if not source or source["state"] != "running" or source["epoch"] != turn["epoch"] or source["attempt"] != turn["attempt"]:
                raise WorkbenchError(409, "turn_stopped", "这轮已停止或变更。")
            text = user_request(source["text"])
            quote = user_request(args["user_quote"])
            task = continuation(db, turn, context, text)
            if not quote or quote not in text or not (may_propose(text) and ACTION.search(quote) or task):
                raise WorkbenchError(409, "user_intent_not_verified", "本轮没有明确的制作指令，继续讨论。")
            existing = db.execute("SELECT * FROM art_plans WHERE turn_id=? ORDER BY rev DESC LIMIT 1", (turn["id"],)).fetchone()
            if existing:
                raise WorkbenchError(409, "plan_already_exists", "本轮已有固定计划，请检查原计划后再提出新的修改。",
                                     plan_id=existing["id"])
            refs = context.get("refs", [])
            roles = {r["version_id"] for r in refs}
            origin = None
            if base:
                version = version_for(db, base, project)
                if base not in roles and base not in text and (not task or base not in task["allowed_base_versions"]):
                    raise WorkbenchError(409, "base_not_confirmed", "请在这条消息中固定要处理的确切版本。")
                origin = {"version_id": base, "asset_id": version["asset_id"], "sha256": version["blob"]}
            if method == CROP_METHOD:
                if not base:
                    raise WorkbenchError(422, "base_required", "请选择要裁切的版本。")
                crop_rect(params, version["width"], version["height"])
            elif method == "local.refine@1":
                from .pipeline_catalog import validate_params
                validate_params(method, params)
            state = "needs_decision"
            decision = "请核对计划的基底、范围和工序参数。"
            role = "video" if method == "provider.video@1" else "image"
            if method == CROP_METHOD and exact_crop(text, refs, base, params):
                state, decision = "authorized", None
            elif method == "local.refine@1" and base and params.get("scope", {}).get("kind") == "frames":
                fixed = FRAMES.findall(text)
                scope = params["scope"]
                if (len(fixed) == 1 and tuple(map(int, fixed[0])) == (scope.get("first"), scope.get("last"))
                        and params.get("operation") == "retime"
                        and re.search(r"\b" + re.escape(str(params.get("settings", {}).get("duration_ms"))) + r"\s*(?:ms|毫秒)", text, re.I)
                        and re.search(r"时长|改速|重定时|retime", text, re.I)
                        and not COMPLEX.search(text) and not any(r.get("purpose") == "preserve" for r in refs)):
                    state, decision = "authorized", None
            elif method in PROVIDER_METHODS:
                frozen_config(db, context.get("models", {}), role)
                if not COMPLEX.search(text):
                    # This creates an inert provider proposal. Only approval
                    # of the exact work hash reserves budget and dispatches.
                    state, decision = "authorized", None
            elif found.get("available") is False:
                raise WorkbenchError(409, "method_unavailable", found.get("reason") or "当前方法没有可用的执行环境。")
            plan = new_id("plan")
            step = {"method": method, "method_pack": selected_pack,
                    "base": origin, "params": params, "refs": refs, "depends_on": [], "output_name": args.get("output_name"),
                    "produces": args.get("produces", [])}
            detail = {"goal": quote, "source_text": source["text"], "branch_parent_id": context.get("branch_parent_id"),
                      "decision": decision, "models": context.get("models", {}), "spec": context["spec"],
                      **task_detail(db, turn, args, context, task, params, method)}
            check_outputs([step], detail)
            digest = sha(serialize({"plan": plan, "rev": 1, "detail": detail, "steps": [step]}).encode())
            now = timestamp()
            db.execute("INSERT INTO art_plans VALUES(?,1,?,?,?,?,?,?,?,?)",
                       (plan, project, turn["id"], turn["message_id"], state, serialize(detail), digest, now, now))
            db.execute("INSERT INTO art_plan_steps VALUES(?,1,'make',0,'pending',?,NULL)", (plan, serialize(step)))
            event(db, project, "plan.created", plan, turn_id=turn["id"], state=state)
            close_prior_wait(db, task)
            return {"id": plan, "rev": 1, "state": state, "proposal_hash": digest}

        created = self.ws.command(f"{turn['id']}.plan", key, args, apply)
        if created["state"] == "authorized":
            self.launch(created["id"], created["rev"])
        return self.get(created["id"], created["rev"])

    def get(self, identifier, rev=None):
        with self.ws.transaction() as db:
            row = db.execute("SELECT * FROM art_plans WHERE id=? AND (? IS NULL OR rev=?) ORDER BY rev DESC LIMIT 1",
                             (identifier, rev, rev)).fetchone()
            if not row:
                raise WorkbenchError(404, "plan_not_found", "没有找到此计划。")
            return read_plan(db, row)

    def revise(self, turn, args, key):
        return self.propose_sequence(turn, args, key, repairing={
            "work_id": args["work_id"], "inspection_blob": args["inspection_sha256"],
            "summary": str(args["summary"])[:1000]})

    def repair_steps(self, turn, args, basis):
        """Carry approved unfinished steps forward against the repaired result."""
        supplied = args["steps"]
        if not isinstance(supplied, list) or not supplied or any(not isinstance(s, dict) or "id" not in s for s in supplied):
            raise WorkbenchError(422, "invalid_plan_steps", "返工需给出具体处理步骤。")
        replacement = args.get("replacement_step", supplied[0]["id"])
        ids = {s["id"] for s in supplied if isinstance(s["id"], str)}
        if replacement not in ids:
            raise WorkbenchError(422, "invalid_repair_replacement", "请指明哪一步产出替代当前失败结果。")
        with self.ws.transaction() as db:
            plan = db.execute("SELECT * FROM art_plans WHERE turn_id=? ORDER BY rev DESC LIMIT 1", (turn["id"],)).fetchone()
            review = json.loads(plan["detail"]).get("review") or {} if plan else {}
            if (not plan or plan["state"] != "blocked" or review.get("work_id") != basis["work_id"]
                    or review.get("inspection_blob") != basis["inspection_blob"]):
                raise WorkbenchError(409, "repair_source_changed", "返工依据已变化，未提交新工作。")
            old = db.execute("SELECT * FROM art_plan_steps WHERE plan_id=? AND plan_rev=? ORDER BY position",
                             (plan["id"], plan["rev"])).fetchall()
            failed = next((s["step_id"] for s in old if s["work_id"] == basis["work_id"]), None)
            completed = {}
            for step in old:
                if step["state"] == "completed" and step["work_id"] and step["step_id"] != failed:
                    version = db.execute("SELECT id FROM versions WHERE work_id=?", (step["work_id"],)).fetchone()
                    if version:
                        completed[step["step_id"]] = version[0]
            result = [dict(s) for s in supplied]
            basis["preserved_packages"] = {}
            for step in old:
                if step["state"] == "pending" and step["step_id"] not in ids:
                    basis["preserved_packages"][step["step_id"]] = json.loads(step["detail"]).get("method_pack")
                    result.append({"id": step["step_id"], **{k: v for k, v in json.loads(step["detail"]).items()
                        if k in ("title", "output_name", "produces", "method", "params", "base_version_id", "base_step", "depends_on")}})
            for step in result:
                base_step = step.get("base_step")
                if base_step == failed and step["id"] != replacement:
                    step["base_step"] = replacement
                    step.pop("base_version_id", None)
                elif base_step in completed and base_step not in ids:
                    step["base_version_id"] = completed[base_step]
                    step.pop("base_step")
                step["depends_on"] = [replacement if d == failed else d for d in step.get("depends_on", [])
                                      if d not in completed or d in ids]
            return result

    def propose_sequence(self, turn, args, key, *, repairing=None):
        from .method_packs import MethodPacks
        context = json.loads(turn["context"])
        project = context["project_id"]
        steps = self.repair_steps(turn, args, repairing) if repairing else args.get("steps")
        if not isinstance(steps, list) or not 1 <= len(steps) <= 12:
            raise WorkbenchError(422, "invalid_plan_steps", "计划需有 1–12 个明确步骤。")
        available = {m["id"] for m in self.service.methods()}
        normalized, seen = [], set()
        for step in steps:
            from .naming import title_value
            if isinstance(step, dict):
                title_value(step.get("title"))
            if (not isinstance(step, dict) or set(step) - {"id", "title", "output_name", "produces", "method", "params", "base_version_id", "base_step", "depends_on"}
                    or not isinstance(step.get("id"), str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,40}", step["id"])
                    or step["id"] in seen or not isinstance(step.get("params"), dict) or step.get("method") not in available
                    or len(serialize(step["params"])) > 32_000
                    or set(step["params"]) & {"connection_id", "api_key", "base_url", "command"}):
                raise WorkbenchError(422, "invalid_plan_steps", "步骤编号、方法或配方无效。")
            dependencies = step.get("depends_on", [])
            if not isinstance(dependencies, list) or any(not isinstance(d, str) for d in dependencies):
                raise WorkbenchError(422, "invalid_plan_dependencies", "步骤依赖需要编号列表。")
            if step.get("base_step"):
                dependencies = list(dict.fromkeys([*dependencies, step["base_step"]]))
            if set(dependencies) - seen or (step.get("base_step") and step.get("base_version_id")):
                raise WorkbenchError(422, "invalid_plan_dependencies", "依赖须在本计划前部，不能有环或未知步骤。")
            preserved = (repairing or {}).get("preserved_packages", {})
            normalized.append({**step, "depends_on": dependencies, "refs": context.get("refs", []),
                               "method_pack": preserved[step["id"]] if step["id"] in preserved else
                                   MethodPacks(self.service).selected(project, step["method"])})
            seen.add(step["id"])

        def apply(db):
            source = db.execute("SELECT t.state,t.epoch,m.text FROM chat_turns t JOIN messages m ON m.id=t.message_id WHERE t.id=?",
                                (turn["id"],)).fetchone()
            text = user_request(source["text"]) if source else ""
            quote = user_request(args.get("user_quote", ""))
            if not source or source["state"] != "running" or source["epoch"] != turn["epoch"]:
                raise WorkbenchError(409, "turn_stopped", "这轮制作已停止或变更。")
            previous = None
            if repairing:
                from .task_context import snapshot
                previous = db.execute("SELECT * FROM art_plans WHERE turn_id=? ORDER BY rev DESC LIMIT 1", (turn["id"],)).fetchone()
                old = json.loads(previous["detail"]) if previous else {}
                review = old.get("review") or {}
                if (not previous or previous["state"] != "blocked" or review.get("outcome") != "needs_revision"
                        or review.get("work_id") != repairing["work_id"]
                        or review.get("inspection_blob") != repairing["inspection_blob"]):
                    raise WorkbenchError(409, "repair_source_changed", "返工依据已变化，请读取当前检查，未重复制作。")
                task = snapshot(db, previous)
                quote = old["goal"]
            else:
                task = continuation(db, turn, context, text)
            if (not repairing and (not quote or quote not in text or
                    not (may_propose(text) and ACTION.search(quote) or task))):
                raise WorkbenchError(409, "user_intent_not_verified", "本轮尚无可核对的明确制作指令。")
            if not repairing and db.execute("SELECT 1 FROM art_plans WHERE turn_id=?", (turn["id"],)).fetchone():
                raise WorkbenchError(409, "plan_already_exists", "本轮已有固定计划，请先处理原计划。")
            for step in normalized:
                base = step.get("base_version_id")
                if base:
                    version = version_for(db, base, project)
                    if base not in {r["version_id"] for r in context["refs"]} and base not in text and (not task or base not in task["allowed_base_versions"]):
                        raise WorkbenchError(409, "base_not_confirmed", "计划的基底须由当前消息固定。")
                    step["base"] = {"version_id": base, "sha256": version["blob"], "asset_id": version["asset_id"]}
                else:
                    step["base"] = None
                if step["method"] in ("provider.generate@1", "provider.edit@1", "provider.video@1"):
                    frozen_config(db, context.get("models", {}), "video" if step["method"] == "provider.video@1" else "image")
            identifier, now = previous["id"] if previous else new_id("plan"), timestamp()
            rev = previous["rev"] + 1 if previous else 1
            detail = {**(json.loads(previous["detail"]) if previous else {}),
                      "goal": quote, "source_text": source["text"], "spec": context["spec"], "models": context.get("models", {}),
                      "branch_parent_id": context.get("branch_parent_id"), "decision": "请核对整条工序、依赖和修改范围。",
                      **task_detail(db, turn, args, context, task, normalized[0]["params"], normalized[0]["method"])}
            check_outputs(normalized, detail)
            state = "needs_decision"
            if repairing:
                signature = sha(serialize([{
                    "method": s["method"], "params": s["params"],
                    "base_sha256": s["base"]["sha256"] if s.get("base") else None,
                    "base_step": s.get("base_step"), "depends_on": s["depends_on"],
                } for s in normalized]).encode())
                if json.loads(previous["detail"]).get("repair", {}).get("recipe_hash") == signature:
                    raise WorkbenchError(409, "repair_no_progress", "同一输入上的相同修复配方未带来新进展，请改用有依据的处理方案。")
                repairing["recipe_hash"] = signature
                detail.update(review=None, repair=repairing, decision=None,
                    remaining_steps=[json.loads(s[0]) for s in db.execute(
                        "SELECT detail FROM art_plan_steps WHERE plan_id=? AND plan_rev=? AND state='pending' ORDER BY position",
                        (identifier, previous["rev"]))])
                # These are new candidates under an already approved goal.
                # Provider steps still park on their exact generation approval.
                state = "authorized"
            digest = sha(serialize({"plan": identifier, "rev": rev, "detail": detail, "steps": normalized}).encode())
            db.execute("INSERT INTO art_plans VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (identifier, rev, project, turn["id"], turn["message_id"], state, serialize(detail), digest, now, now))
            for position, step in enumerate(normalized):
                db.execute("INSERT INTO art_plan_steps VALUES(?,?,?,?,'pending',?,NULL)",
                           (identifier, rev, step["id"], position, serialize(step)))
            event(db, project, "plan.revised" if repairing else "plan.created", identifier,
                  turn_id=turn["id"], state=state, rev=rev, steps=len(normalized))
            close_prior_wait(db, task)
            return {"id": identifier, "rev": rev, "state": state}
        receipt = self.ws.command(f"{turn['id']}.plan.repair" if repairing else f"{turn['id']}.plan.sequence", key, args, apply)
        if receipt["state"] == "authorized":
            self.launch(receipt["id"], receipt["rev"])
        return self.get(receipt["id"], receipt["rev"])

    def launch(self, identifier, rev):
        from .production import Production
        with self.ws.transaction() as db:
            plan = db.execute("SELECT * FROM art_plans WHERE id=? AND rev=?", (identifier, rev)).fetchone()
            turn = db.execute("SELECT state FROM chat_turns WHERE id=?", (plan["turn_id"],)).fetchone()
            if plan["state"] not in ("authorized", "running") or turn["state"] in ("stopped", "interrupted"):
                return
            row = db.execute("SELECT * FROM art_plan_steps WHERE plan_id=? AND plan_rev=? AND state='pending' ORDER BY position LIMIT 1",
                             (identifier, rev)).fetchone()
            if row is None:
                return
            step, detail = json.loads(row["detail"]), json.loads(plan["detail"])
            for dependency in step.get("depends_on", []):
                required = db.execute("SELECT * FROM art_plan_steps WHERE plan_id=? AND plan_rev=? AND step_id=?",
                                      (identifier, rev, dependency)).fetchone()
                if required is None or required["state"] != "completed":
                    return
            if step.get("base_step"):
                required = db.execute("SELECT work_id FROM art_plan_steps WHERE plan_id=? AND plan_rev=? AND step_id=?",
                                      (identifier, rev, step["base_step"])).fetchone()
                base = db.execute("SELECT id,blob,asset_id FROM versions WHERE work_id=?", (required["work_id"],)).fetchone()
                if base is None:
                    return
                step["base"] = {"version_id": base["id"], "sha256": base["blob"], "asset_id": base["asset_id"]}
                step["refs"] = [{**ref, "role": "baseline"} if ref.get("purpose") == "base" or ref.get("role") == "source"
                                else ref for ref in step["refs"]]
            link = {"plan_id": identifier, "plan_rev": rev, "step_id": row["step_id"], "proposal_hash": plan["proposal_hash"]}
        try:
            Production(self.service).submit(f"{identifier}:{rev}:{row['step_id']}", plan["project_id"], step["method"],
                                            step["base"]["version_id"] if step["base"] else None, step["params"], step["refs"],
                                            origin_turn=plan["turn_id"], plan_link=link, title=step.get("output_name"))
        except WorkbenchError as exc:
            if exc.code == "plan_changed":
                return
            with self.ws.transaction(write=True) as db:
                if guarded_step(db, link):
                    db.execute("UPDATE art_plans SET state='blocked',detail=?,updated_at=? WHERE id=? AND rev=?",
                               (serialize({**detail, "error": exc.as_dict()}), timestamp(), identifier, rev))
                    event(db, plan["project_id"], "plan.blocked", identifier, turn_id=plan["turn_id"], code=exc.code)

    def decide(self, key, identifier, body):
        action, digest, rev = body.get("action"), body.get("proposal_hash"), body.get("plan_rev")
        if action not in ("confirm", "dismiss") or type(rev) is not int or not isinstance(digest, str):
            raise WorkbenchError(422, "invalid_plan_decision", "请选择计划修订及对应决定。")

        def apply(db):
            row = db.execute("""
                SELECT p.*,t.state AS turn_state FROM art_plans p JOIN chat_turns t ON t.id=p.turn_id
                WHERE p.id=? ORDER BY p.rev DESC LIMIT 1""", (identifier,)).fetchone()
            if not row or row["rev"] != rev or row["proposal_hash"] != digest or row["state"] != "needs_decision":
                raise WorkbenchError(409, "plan_changed", "计划已变化，请重新读取。没有派发工作。")
            if row["turn_state"] in ("stopped", "interrupted"):
                raise WorkbenchError(409, "turn_stopped", "原轮已经停止或中断。")
            state = "authorized" if action == "confirm" else "dismissed"
            db.execute("UPDATE art_plans SET state=?,updated_at=? WHERE id=? AND rev=?", (state, timestamp(), identifier, rev))
            event(db, row["project_id"], "plan.decided", identifier, turn_id=row["turn_id"], state=state, proposal_hash=digest)
            return {"id": identifier, "plan_rev": rev, "state": state, "proposal_hash": digest}
        result = self.ws.command(f"{identifier}.decision", key, body, apply)
        if result["state"] == "authorized":
            self.launch(identifier, rev)
        return self.get(identifier, rev)

    def resolve_review(self, key, identifier, body):
        """Resolve a host-derived canvas choice; never accept executable client params."""
        from .task_context import snapshot, decision
        def apply(db):
            plan = db.execute("SELECT * FROM art_plans WHERE id=? ORDER BY rev DESC LIMIT 1", (identifier,)).fetchone()
            if (not plan or plan["state"] != "blocked" or body.get("plan_rev") != plan["rev"]
                    or body.get("proposal_hash") != plan["proposal_hash"]):
                raise WorkbenchError(409, "plan_changed", "制作已更新，请重新查看返工内容。")
            task = snapshot(db, plan)
            choice = decision(db, task)
            option = next((o for o in (choice or {}).get("options", []) if o["id"] == body.get("choice")), None)
            if not option or choice["kind"] != "canvas" or choice["hash"] != body.get("decision_hash"):
                raise WorkbenchError(409, "decision_changed", "返工依据或处理选项已变化，没有提交新工作。")
            owner = db.execute("SELECT * FROM chat_turns WHERE id=?", (plan["turn_id"],)).fetchone()
            if owner["state"] not in ("waiting_decision", "completed"):
                raise WorkbenchError(409, "task_in_progress", "此制作正在执行或已停止，请先查看当前记录。")
            detail = json.loads(plan["detail"])
            rev = plan["rev"] + 1
            detail.update(title=task["title"], objective=task["objective"], deliverables=task["deliverables"],
                          root_plan_id=task["root_id"], review=None, decision=None,
                          resolution={"choice": option["id"], "version_id": choice["version_id"],
                                      "decision_hash": choice["hash"], "confirmed_by": key})
            steps = []
            if option["id"] == "fit_canvas":
                base = version_for(db, choice["version_id"], plan["project_id"])
                steps = [{"method": option["method"], "params": option["params"], "title": "等比适配画布",
                          "base": {"version_id": base["id"], "asset_id": base["asset_id"], "sha256": base["blob"]},
                          "refs": [], "depends_on": [], "local_decision": True}]
            remaining = [{"step_id": r["step_id"], **json.loads(r["detail"])} for r in db.execute(
                "SELECT * FROM art_plan_steps WHERE plan_id=? AND plan_rev=? AND state='pending' ORDER BY position",
                (identifier, plan["rev"]))]
            if remaining:
                # Do not silently dispatch an old recipe against a newly
                # selected canvas/base; preserve it for explicit continuation.
                detail["remaining_steps"] = remaining
            digest = sha(serialize({"id": identifier, "rev": rev, "detail": detail, "steps": steps}).encode())
            state = "authorized" if steps else "completed"
            now = timestamp()
            db.execute("INSERT INTO art_plans VALUES(?,?,?,?,?,?,?,?,?,?)", (identifier, rev, plan["project_id"],
                plan["turn_id"], plan["message_id"], state, serialize(detail), digest, now, now))
            for index, step in enumerate(steps):
                db.execute("INSERT INTO art_plan_steps VALUES(?,?,?,?,'pending',?,NULL)",
                           (identifier, rev, "adapt_canvas", index, serialize(step)))
            db.execute("UPDATE chat_turns SET state=?,epoch=epoch+1,error=NULL,updated_at=? WHERE id=?",
                       ("waiting_decision" if steps else "completed", now, plan["turn_id"]))
            event(db, plan["project_id"], "plan.review_resolved", identifier, rev=rev, choice=option["id"],
                  decision_hash=choice["hash"], version_id=choice["version_id"])
            return {"id": identifier, "rev": rev, "state": state}
        result = self.ws.command(identifier + ".review_resolution", key, body, apply)
        if result["state"] == "authorized":
            self.launch(identifier, result["rev"])
        return self.get(identifier, result["rev"])
