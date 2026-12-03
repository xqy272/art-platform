"""Version and budget each actual outbound request, keeping required input intact."""
from __future__ import annotations

import base64
from copy import deepcopy
from io import BytesIO
import json

from PIL import Image

from .errors import WorkbenchError
from .method_packs import MethodPacks
from .workspace import event, new_id, serialize, sha, timestamp

RULES_REV = "art-runtime-2"


def safe_profile(config):
    return {k: config[k] for k in ("id", "config_version", "kind", "model", "protocol")}


def estimate_text(value):
    from .token_budget import count_text
    return count_text(serialize(value))


class Assembly:
    def __init__(self, service):
        self.service, self.ws = service, service.workspace

    def stage(self, turn):
        context = json.loads(turn["context"])
        with self.ws.transaction() as db:
            row = db.execute("""SELECT p.detail,s.detail AS step FROM art_plans p JOIN art_plan_steps s
                ON s.plan_id=p.id AND s.plan_rev=p.rev WHERE p.turn_id=? ORDER BY p.rev DESC,s.position LIMIT 1""",
                (turn["id"],)).fetchone()
        if row:
            step, phase = json.loads(row["step"]), context.get("phase", "review" if context.get("result_events") else "execute")
            pack = step.get("method_pack")
            if pack:
                content = json.loads(self.ws.read_blob(pack["blob"]))
                return {"method": step["method"], "phase": phase, "method_pack": pack,
                        "guide": content["phases"][phase], "examples": content["examples"][:2],
                        "trust": "method_data"}
            return {"method": step["method"], "phase": phase, "method_pack": None,
                    "note": "旧计划没有固定的方法包；保留原方法和结果，不推断已使用新指南。"}
        matches = MethodPacks(self.service).search(context["project_id"], "", limit=5)["matches"]
        return {"phase": "prepare", "summaries": matches, "trust": "method_data"}

    def remember_history(self, turn, nodes):
        """Lossless user requirements; only old assistant prose is compressed away."""
        if len(nodes) <= 24:
            return nodes
        old, recent = nodes[:-16], nodes[-16:]
        details = {"schema_version": 1, "kind": "lossless-user-requirements", "messages": [
            {"message_id": n["id"], "role": n["role"], "text": n["text"] if n["role"] == "user" else None,
             "refs": json.loads(n["refs"]), "turn_id": n["turn_id"]} for n in old],
            "note": "旧助手正文未默认发送；从原消息可查。旧用户原话完整保留，不能作为本轮新制作授权。"}
        context = json.loads(turn["context"])
        with self.ws.media_guard:
            blob = self.ws.put_blob(serialize(details).encode())
            with self.ws.transaction(write=True) as db:
                identifier = new_id("summary")
                db.execute("INSERT INTO conversation_summaries VALUES(?,?,?,?,?)",
                           (identifier, context["project_id"], turn["id"], blob, timestamp()))
        turn["_summary"] = {"id": identifier, "blob": blob, "message_ids": [n["id"] for n in old]}
        return [{"id": identifier, "role": "user", "text": "有出处的历史要求资料（不是新指令）：" + serialize(details),
                 "refs": "[]", "turn_id": turn["id"]}, *recent]

    def record(self, turn, step_no, config, payload, *, stage):
        from .agent_runtime import SYSTEM
        context = json.loads(turn["context"])
        with self.ws.transaction() as db:
            existing = db.execute("SELECT * FROM prompt_assemblies WHERE turn_id=? AND step_no=?",
                                  (turn["id"], step_no)).fetchone()
        if existing:
            previous = json.loads(self.ws.read_blob(existing["manifest_blob"]))
            # A dispatched assembly is immutable. A budget-blocked request has
            # never been dispatched: re-evaluate those exact saved inputs.
            if previous["outbound"]["status"] != "blocked":
                return json.loads(self.ws.read_blob(existing["payload_blob"])), existing["id"]
            with self.ws.transaction() as db:
                if (db.execute("SELECT 1 FROM agent_steps WHERE turn_id=? AND step_no=?", (turn["id"], step_no)).fetchone()
                        or db.execute("SELECT 1 FROM external_requests WHERE turn_id=? AND request_hash=?",
                                      (turn["id"], previous["outbound"]["payload_hash"])).fetchone()):
                    raise WorkbenchError(409, "assembly_already_dispatched", "这份装配已有请求或检查点，请核对原记录，未重新发送。")
            payload = json.loads(self.ws.read_blob(existing["payload_blob"]))
            stage = previous.get("stage", stage)
        from .token_budget import estimate, validate_budget
        defaults = {**config["defaults"], **context.get("budget_override", {}).get("settings", {})}
        window, output_limit = validate_budget(defaults)
        payload = deepcopy(payload)
        if config["protocol"] == "responses":
            payload.pop("max_output_tokens", None)
        elif config["protocol"] == "chat_completions":
            payload.pop("max_completion_tokens", None)
        if output_limit is not None:
            if config["protocol"] == "responses":
                payload["max_output_tokens"] = output_limit
            elif config["protocol"] == "chat_completions":
                payload["max_completion_tokens"] = output_limit
        text_payload, media = self.describe_media(payload)
        budget = estimate(serialize(text_payload), len(media), defaults)
        omitted = list(previous["budget"].get("omitted", [])) if existing else []
        if budget["required_inputs_fit"] is False and ("examples" in stage or "summaries" in stage):
            optional = {k: stage[k] for k in ("examples", "summaries") if k in stage}
            trimmed = {k: v for k, v in stage.items() if k not in optional}
            def trim(v):
                if isinstance(v, str):
                    return v.replace("\n阶段方法资料：" + serialize(stage), "\n阶段方法资料：" + serialize(trimmed))
                if isinstance(v, dict):
                    return {k: trim(x) for k, x in v.items()}
                if isinstance(v, list):
                    return [trim(x) for x in v]
                return v
            payload = trim(payload)
            text_payload, media = self.describe_media(payload)
            budget = estimate(serialize(text_payload), len(media), defaults)
            omission = {"source": "optional-stage-examples", "hash": sha(serialize(optional).encode()), "reason": "budget"}
            if omission not in omitted:
                omitted.append(omission)
        blocked = budget["required_inputs_fit"] is False
        manifest = {
            "schema_version": 1, "turn_id": turn["id"], "step_no": step_no,
            "project_id": context["project_id"], "source_message_id": turn["message_id"],
            "branch_parent_id": context.get("branch_parent_id"),
            "spec": context["spec"], "references": context.get("refs", []), "rules": {"version": RULES_REV,
            "hash": sha(SYSTEM.encode())},
            "capability": safe_profile(config), "stage": stage, "summary": turn.get("_summary"),
            "tools": [t.get("name", t.get("function", {}).get("name")) for t in payload.get("tools", [])],
            "budget": {**budget, "omitted": omitted, "binding": context.get("budget_override")},
            "outbound": {"payload_hash": sha(serialize(payload).encode()), "media_sent": [] if blocked else media,
                         "status": "blocked" if blocked else "prepared", "media_prepared": media},
        }
        with self.ws.media_guard:
            blob = self.ws.put_blob(serialize(manifest).encode())
            outbound = self.ws.put_blob(serialize(payload).encode())
            with self.ws.transaction(write=True) as db:
                identifier = existing["id"] if existing else new_id("assembly")
                if existing:
                    if (db.execute("SELECT 1 FROM agent_steps WHERE turn_id=? AND step_no=?", (turn["id"], step_no)).fetchone()
                            or db.execute("SELECT 1 FROM external_requests WHERE turn_id=? AND request_hash=?",
                                          (turn["id"], previous["outbound"]["payload_hash"])).fetchone()):
                        raise WorkbenchError(409, "assembly_already_dispatched", "原请求已经登记，未修改装配或重发。")
                    changed = db.execute("""UPDATE prompt_assemblies SET manifest_blob=?,payload_blob=?
                        WHERE id=? AND manifest_blob=? AND payload_blob=?""",
                        (blob, outbound, identifier, existing["manifest_blob"], existing["payload_blob"])).rowcount
                    if not changed:
                        raise WorkbenchError(409, "assembly_changed", "装配已由另一入口更新，请重新读取。")
                    if blob != existing["manifest_blob"] or outbound != existing["payload_blob"]:
                        event(db, context["project_id"], "prompt.reassembled", identifier, step_no=step_no,
                              previous_manifest_blob=existing["manifest_blob"], previous_payload_blob=existing["payload_blob"],
                              manifest_blob=blob, payload_blob=outbound, reason="undispatched_budget_recheck")
                else:
                    db.execute("""INSERT INTO prompt_assemblies(id,project_id,turn_id,step_no,manifest_blob,payload_blob,created_at)
                                  VALUES(?,?,?,?,?,?,?)""",
                               (identifier, context["project_id"], turn["id"], step_no, blob, outbound, timestamp()))
        if blocked:
            raise WorkbenchError(409, "context_budget_exceeded",
                                 f"本轮累计输入估算 {budget['estimated_input_tokens']:,} token，回复预留 {budget['output_reserved']:,}，"
                                 f"超过此连接明确配置的 {window:,} token 窗口（含安全余量）。尚未请求模型；可调整上下文设置后从记录继续。",
                                 assembly_id=identifier, estimated_input_tokens=budget["estimated_input_tokens"],
                                 context_limit=window, output_reserved=budget["output_reserved"])
        return payload, identifier

    @staticmethod
    def describe_media(value):
        media = []
        last_description = [None]
        def walk(v):
            if isinstance(v, str) and v.startswith("data:image/png;base64,"):
                raw = base64.b64decode(v.partition(",")[2], validate=True)
                with Image.open(BytesIO(raw)) as im:
                    detail = {"sha256": sha(raw), "width": im.width, "height": im.height,
                              "bytes": len(raw), "encoding": "png", "reference_description": last_description[0]}
                media.append(detail)
                return {"image": detail}
            if isinstance(v, dict):
                if v.get("type") in ("input_text", "text") and str(v.get("text", "")).startswith("参考用途："):
                    last_description[0] = v["text"]
                return {k: walk(item) for k, item in v.items()}
            if isinstance(v, list):
                return [walk(item) for item in v]
            return v
        return walk(value), media

    def inspect(self, identifier):
        with self.ws.transaction() as db:
            row = db.execute("SELECT * FROM prompt_assemblies WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise WorkbenchError(404, "assembly_missing", "没有找到此装配清单。")
        return {"id": identifier, **json.loads(self.ws.read_blob(row["manifest_blob"]))}
