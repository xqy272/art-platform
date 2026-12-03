"""Branch-bound production context and honest progress from domain records."""
from __future__ import annotations

import json
import re

from .naming import artifact_title, method_name
from .workspace import serialize, sha

CONTINUE = re.compile(r"^(?:(?:你|请|可以|好的|好|那就|嗯|现在|直接|就)[，,、\s]*)*(?:继续|接着|完成制作|完成剩余|按原计划|按原要求|照这个做|就这样做|开始吧|同意这份计划|确认这份计划|continue|proceed|go ahead)(?:[^>\n?？]{0,120})$", re.I)
NEGATIVE = re.compile(r"不(?:要|用|能|可|想)?继续|别继续|先别|先不|暂停|停止|只(?:讨论|说明|解释)|为什么|怎么|如何|[?？]|\b(?:don't|do not|stop|why|how)\b", re.I)
NEW_SCOPE = re.compile(r"另(?:外|一)|新(?:的)?(?:角色|作品|项目|任务|目标)|别的|换个|重新设计|改成")


def has_motion(frames, files):
    """Repeated copies of one still are not an animation deliverable."""
    if not isinstance(frames, list) or len(frames) < 2:
        return False
    names = [f.get("file") if isinstance(f, dict) else f for f in frames]
    return all(isinstance(n, str) and n in files for n in names) and len({files[n] for n in names}) > 1


def canvas_required(db, plan, requested):
    """A model's default size is not a user delivery constraint."""
    match = re.fullmatch(r"(\d+)[x×](\d+)", str(requested))
    if not match:
        return False
    detail = json.loads(plan["detail"])
    owner = db.execute("SELECT * FROM chat_turns WHERE id=?", (plan["turn_id"],)).fetchone()
    requirements = detail.get("requirements", brief(db, dict(owner))["requirements"])
    text = "\n".join(r["text"] for r in requirements) + "\n" + detail.get("spec", {}).get("text", "")
    return bool(re.search(r"(?<!\d)" + match[1] + r"\s*[x×*]\s*" + match[2] + r"(?!\d)", text))


def lineage(db, conversation, parent):
    nodes, seen = [], set()
    while parent and parent not in seen:
        row = db.execute("SELECT * FROM messages WHERE id=? AND conversation_id=?", (parent, conversation)).fetchone()
        if row is None:
            break
        nodes.append(dict(row))
        seen.add(parent)
        parent = row["parent_id"]
    return list(reversed(nodes))


def brief(db, turn):
    nodes = lineage(db, turn["conversation_id"], turn["message_id"])
    # All original user requirements remain available separately; the objective
    # is a display/context summary and never substitutes for current permission.
    user = [n["text"] for n in nodes if n["role"] == "user"]
    meaningful = [text for text in user if len(text) > 14 and not re.fullmatch(r"(?:你|请|帮我|直接|完整|完成|制作|吧|。|！|\s)+", text)]
    return {"objective": meaningful[0][:500] if meaningful else user[-1][:200] if user else "",
            "requirements": [{"message_id": n["id"], "text": n["text"]} for n in nodes if n["role"] == "user"]}


def current(db, conversation, parent, selected=None):
    nodes = lineage(db, conversation, parent)
    turns = {n["turn_id"] for n in nodes if n.get("turn_id")}
    if not turns:
        return None
    rows = db.execute("""SELECT p.* FROM art_plans p JOIN chat_turns t ON t.id=p.turn_id
        WHERE t.conversation_id=? AND p.rev=(SELECT MAX(q.rev) FROM art_plans q WHERE q.id=p.id)
        ORDER BY p.created_at DESC""", (conversation,)).fetchall()
    available = [r for r in rows if r["turn_id"] in turns]
    if selected:
        return next((snapshot(db, r) for r in available if r["id"] == selected), None)
    # Revisions/continuations refer to the same root; independent unfinished
    # tasks require an explicit choice rather than guessing the newest one.
    roots = {}
    for row in available:
        detail = json.loads(row["detail"])
        roots.setdefault(detail.get("root_plan_id", row["id"]), row)
    active = [snapshot(db, r) for r in roots.values()]
    active = [t for t in active if t["state"] not in ("dismissed", "stopped")
              and (t["state"] != "completed" or t["pending_outputs"])]
    return active[0] if len(active) == 1 else None


def can_continue(text, task):
    # Quoted material and questions cannot authorize continuation.
    return bool(task and CONTINUE.fullmatch(text.strip()) and not NEGATIVE.search(text) and not NEW_SCOPE.search(text))


def latest_review(db, plan_id):
    row = db.execute("""SELECT payload FROM events WHERE entity_id=? AND kind='plan.result_reviewed'
        ORDER BY seq DESC LIMIT 1""", (plan_id,)).fetchone()
    return json.loads(row[0]) if row else None


def snapshot(db, plan):
    detail = json.loads(plan["detail"])
    owner = db.execute("SELECT * FROM chat_turns WHERE id=?", (plan["turn_id"],)).fetchone()
    source = brief(db, dict(owner))
    works, versions, steps = [], [], []
    title = detail.get("title")
    for step in db.execute("SELECT * FROM art_plan_steps WHERE plan_id=? AND plan_rev=? ORDER BY position", (plan["id"], plan["rev"])):
        params = json.loads(step["detail"])
        recipe = params.get("params", {})
        scope = []
        base = params.get("base")
        if base:
            asset = db.execute("SELECT name FROM assets WHERE id=?", (base.get("asset_id"),)).fetchone()
            scope.append("起点：" + (asset[0][:60] if asset else "固定版本") + " · " + base["version_id"][-6:])
        if recipe.get("width") and recipe.get("height"):
            scope.append(str(recipe["width"]) + " × " + str(recipe["height"]))
        elif recipe.get("size"):
            scope.append(str(recipe["size"]))
        if "x" in recipe and "y" in recipe:
            scope.append("左 " + str(recipe["x"]) + " / 上 " + str(recipe["y"]))
        if params.get("produces"):
            scope.append("产物：" + "、".join(params["produces"]))
        if params.get("output_name"):
            scope.append("作品：" + params["output_name"])
        steps.append({"id": step["step_id"], "title": params.get("title") or method_name(params["method"]),
                      "state": step["state"], "work_id": step["work_id"], "summary": " · ".join(scope),
                      "method": params["method"], "params": recipe})
        if not step["work_id"]:
            continue
        work = db.execute("SELECT * FROM work_orders WHERE id=?", (step["work_id"],)).fetchone()
        if work is None:
            continue
        version = db.execute("""SELECT v.id,v.asset_id,a.name,v.width,v.height,m.kind,m.detail
            FROM versions v JOIN assets a ON a.id=v.asset_id LEFT JOIN version_metadata m ON m.version_id=v.id
            WHERE v.work_id=? ORDER BY v.created_at,v.id LIMIT 1""", (work["id"],)).fetchone()
        display = json.loads(work["context_snapshot"]).get("display", {})
        title = title or display.get("title") or artifact_title(work["method"], json.loads(work["params"]))
        works.append({"id": work["id"], "state": work["state"], "method": work["method"]})
        if version:
            versions.append({k: version[k] for k in ("id", "asset_id", "name", "width", "height", "kind")})
    root = detail.get("root_plan_id", plan["id"])
    ancestor_turns = {n["turn_id"] for n in lineage(db, owner["conversation_id"], owner["message_id"]) if n.get("turn_id")}
    # Keep results of earlier revisions/steps, without copying their work IDs
    # into a new executable revision or implying they ran again.
    for version in db.execute("""SELECT DISTINCT v.id,v.asset_id,a.name,v.width,v.height,m.kind
        ,p.turn_id FROM versions v JOIN assets a ON a.id=v.asset_id LEFT JOIN version_metadata m ON m.version_id=v.id
        JOIN art_plan_steps s ON s.work_id=v.work_id JOIN art_plans p ON p.id=s.plan_id AND p.rev=s.plan_rev
        WHERE p.project_id=? AND (p.id=? OR json_extract(p.detail,'$.root_plan_id')=?)
        ORDER BY v.created_at,v.id""", (plan["project_id"], root, root)):
        if version["turn_id"] in ancestor_turns and not any(v["id"] == version["id"] for v in versions):
            versions.append({k: version[k] for k in ("id", "asset_id", "name", "width", "height", "kind")})
    if not title:
        first = db.execute("SELECT detail FROM art_plan_steps WHERE plan_id=? AND plan_rev=? ORDER BY position LIMIT 1",
                           (plan["id"], plan["rev"])).fetchone()
        step = json.loads(first[0]) if first else {}
        title = artifact_title(step.get("method", ""), step.get("params", {}))
    objective = detail.get("objective") or source["objective"] or detail.get("goal", title)
    original = "\n".join(r["text"] for r in detail.get("requirements", source["requirements"]))
    requested = detail.get("deliverables") or ([{"label": label, "kind": "sequence"} for label in ("行走", "跳跃", "攻击")
        if label in original] if "动画" in original else [])
    # A readable PNG, or even a single unnamed sequence, does not fulfill every
    # requested action. Require matching action metadata or an explicit output
    # binding and an actual sequence/video result.
    fulfilled = set()
    aliases = {"walk": "行走", "run": "奔跑", "jump": "跳跃", "attack": "攻击", "idle": "待机"}
    for version in versions:
        meta = db.execute("SELECT detail,files FROM version_metadata WHERE version_id=?", (version["id"],)).fetchone()
        content = json.loads(meta[0]) if meta else {}
        files = json.loads(meta[1]) if meta else {}
        for clip in content.get("clips", []):
            if has_motion(clip.get("frames"), files):
                fulfilled.add(aliases.get(clip.get("action"), clip.get("action")))
        if version["kind"] == "sequence" and has_motion(content.get("frames"), files) and content.get("action"):
            fulfilled.add(aliases.get(content["action"], content["action"]))
        # A single explicitly named image deliverable can be matched by actual
        # type. Three differently named actions require actual action bindings.
        if len(requested) == 1 and requested[0].get("kind") == "image" and version["kind"] in ("image", "pixel"):
            fulfilled.add(requested[0]["label"])
        binding = db.execute("""SELECT s.detail FROM art_plan_steps s JOIN versions v ON v.work_id=s.work_id
            WHERE v.id=?""", (version["id"],)).fetchone()
        produces = json.loads(binding[0]).get("produces", []) if binding else []
        expected = {r["label"]: r.get("kind") for r in requested}
        for name in produces if isinstance(produces, list) and len(produces) == 1 else []:
            kind = expected.get(name)
            if ((kind == "image" and version["kind"] in ("image", "pixel"))
                    or (kind == "sequence" and version["kind"] == "sequence" and has_motion(content.get("frames"), files))
                    or (kind == "video" and content.get("source_video_frames") and has_motion(content.get("frames"), files))
                    or (kind == "character" and version["kind"] == "character" and
                        any(has_motion(c.get("frames"), files) for c in content.get("clips", [])))
                    or (kind == "map" and version["kind"] in ("tilemap", "terrain", "map"))
                    or (kind == "ui" and version["kind"] == "ui")
                    or (kind == "effect" and version["kind"] == "effect" and has_motion(content.get("frames"), files))
                    or (kind == "package" and content.get("package_file") in files)):
                fulfilled.add(name)
    pending_outputs = [r["label"] for r in requested if r["label"] not in fulfilled and
                       re.sub(r"(?:动画|动作|序列)$", "", r["label"]) not in fulfilled]
    review = detail.get("review") if "review" in detail else latest_review(db, plan["id"])
    return {"id": plan["id"], "root_id": detail.get("root_plan_id", plan["id"]), "rev": plan["rev"],
            "proposal_hash": plan["proposal_hash"], "state": plan["state"], "turn_id": plan["turn_id"],
            "message_id": owner["assistant_id"] or plan["message_id"], "title": title, "objective": objective,
            "steps": steps, "works": works, "versions": versions, "pending_outputs": pending_outputs,
            "deliverables": requested,
            "remaining_steps": detail.get("remaining_steps", []),
            "review": review, "source_message_ids": [r["message_id"] for r in source["requirements"]],
            "allowed_base_versions": [v["id"] for v in versions]}


def decision(db, task):
    result = _decision(db, task)
    if result:
        result["hash"] = sha(serialize({"plan": task["id"], "rev": task["rev"], "review": task.get("review"),
                                         "decision": result}).encode())
    return result


def _decision(db, task):
    review = task.get("review") or {}
    if review.get("outcome") != "needs_revision" or not review.get("work_id"):
        return None
    row = db.execute("""SELECT v.id,v.width,v.height,m.detail FROM versions v
        LEFT JOIN version_metadata m ON m.version_id=v.id WHERE v.work_id=? LIMIT 1""", (review["work_id"],)).fetchone()
    if not row:
        return {"kind": "revision", "summary": "这一步没有可用结果，需要重新选择制作路线。", "options": []}
    metadata = json.loads(row["detail"]) if row["detail"] else {}
    technical = metadata.get("technical", {})
    from .review_guidance import technical_issues
    work = db.execute("SELECT params FROM work_orders WHERE id=?", (review["work_id"],)).fetchone()
    issues = technical_issues(metadata, json.loads(work[0]) if work else {})
    if issues:
        return {"kind": "revision", "summary": issues[0]["summary"], "detail": issues[0]["next_step"],
                "version_id": row["id"], "issues": issues, "options": []}
    requested = technical.get("requested_size", "")
    match = re.fullmatch(r"(\d+)[x×](\d+)", str(requested))
    if technical.get("size_matches_request") is False and match:
        w, h = map(int, match.groups())
        plan = db.execute("SELECT * FROM art_plans WHERE id=? AND rev=?", (task["id"], task["rev"])).fetchone()
        hard = canvas_required(db, plan, requested)
        return {"kind": "canvas", "summary": f"设定图实际为 {row['width']} × {row['height']}，与请求的 {w} × {h} 不同。",
                "requires_choice": hard,
                "detail": "你的要求指定了画布尺寸，请先决定如何处理。等比适配会补透明留白，原图保留。" if hard else
                    "这与本次生成参数不同，但你未要求这个画布尺寸。可沿用当前图继续，之后按需适配；不影响原图。",
                "version_id": row["id"], "options": [
                    {"id": "fit_canvas", "label": "等比适配画布", "method": "local.canvas@1",
                     "params": {"width": w, "height": h, "fit": "contain"}},
                    {"id": "keep_canvas", "label": "沿用现有画幅"},
                ]}
    return {"kind": "revision", "summary": "这版还需要修复，检查依据和现有成果已经保留。",
            "detail": "助手会根据已有检查提出具体修复工序；需要新增生成时，先给出提案供批准。",
            "version_id": row["id"], "issues": [], "options": []}


def activities(db, conversation, messages, turns):
    plans = db.execute("""SELECT p.* FROM art_plans p JOIN chat_turns t ON t.id=p.turn_id
        WHERE t.conversation_id=? AND p.rev=(SELECT MAX(q.rev) FROM art_plans q WHERE q.id=p.id)
        ORDER BY p.created_at,p.rev""", (conversation,)).fetchall()
    grouped, mapping = {}, {}
    for plan in plans:
        task = snapshot(db, plan)
        grouped[plan["id"]] = task
        mapping[plan["turn_id"]] = plan["id"]
    for turn in turns:
        if turn["id"] in mapping:
            continue
        message = next((m for m in messages if m["id"] == turn["message_id"]), None)
        if message:
            frozen = json.loads(db.execute("SELECT context FROM chat_turns WHERE id=?", (turn["id"],)).fetchone()[0])
            bound = frozen.get("task")
            if bound and frozen.get("continues_task") and bound["id"] in grouped:
                mapping[turn["id"]] = bound["id"]
                continue
            related = current(db, conversation, message["parent_id"])
            if related and (frozen.get("continues_task") or can_continue(message["text"], related)):
                mapping[turn["id"]] = related["id"]
    for identifier, task in grouped.items():
        owner = db.execute("SELECT message_id FROM chat_turns WHERE id=?", (task["turn_id"],)).fetchone()
        ancestors = {n["turn_id"] for n in lineage(db, conversation, owner["message_id"]) if n.get("turn_id")}
        related = [t for t in turns if mapping.get(t["id"]) == identifier or
                   (t["id"] in ancestors and grouped.get(mapping.get(t["id"]), {}).get("root_id") == task["root_id"])]
        task["turn_ids"] = [t["id"] for t in related]
        anchors = [m["id"] for m in messages if m["role"] == "assistant" and m.get("turn_id") in task["turn_ids"]]
        task["anchor_message_id"] = anchors[-1] if anchors else task["message_id"]
        task["decision"] = decision(db, task)
        task["active_turns"] = [{"id": t["id"], "state": t["state"]} for t in related
                                if t["state"] in ("queued", "running", "waiting_work", "waiting_decision")]
        if task["pending_outputs"] and " · " in task["title"]:
            task["title"] = task["title"].split(" · ")[0] + " · 角色动画"
        if any(t["state"] in ("queued", "running") for t in task["active_turns"]):
            task["status"] = "planning"
        elif task["state"] == "needs_decision":
            task["status"] = "scope"
        elif any(w["state"] == "waiting_approval" for w in task["works"]):
            task["status"] = "approval"
        elif task["decision"] and task["state"] == "blocked":
            task["status"] = "revision" if task["decision"].get("requires_choice", True) else "partial"
        elif any(w["state"] in ("queued", "running") for w in task["works"]):
            task["status"] = "working"
        elif task["state"] == "reviewing":
            task["status"] = "checking"
        elif task["versions"]:
            task["status"] = "partial" if task["pending_outputs"] else "ready"
        else:
            task["status"] = "attention"
        task["attempt_errors"] = [{"turn_id": t["id"], "error": t["error"]} for t in related if t.get("error")]
    return list(grouped.values()), mapping
