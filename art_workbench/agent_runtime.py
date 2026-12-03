"""Bounded function-only Agent with durable streaming and provider receipts."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import logging
import os
import subprocess
from threading import Event, Thread
import time
from itertools import count

from .connections import Connections
from .errors import WorkbenchError
from .model_wire import decode_response, invalid
from .references import reference_label
from .service import public_version, version_for
from .workspace import event, new_id, serialize, sha, timestamp

log = logging.getLogger(__name__)
SYSTEM = """你是此本地2D美术项目的制作助手。用中文自然讨论目标和反馈。
只使用提供的函数；没有shell、任意网络或个人Agent的其他工具。
分清讨论、生产请求、候选、采用和交付：普通讨论不执行制作；不能声称自己尚未执行的操作已经成功。
引用以固定版本和用途为准，保留项、角色身份、风格、蒙版和时序约束必须继承。
生产时优先发现现有完整工序，参数不足先明确澄清；不把新工具名称或图像kind冒充实际能力。
生成和参考编辑请求需要列明连接、真实输入、用途和费用范围，未经批准不派发。
工具返回候选时解释实际结果、可审位置、失败与下一步；采用与交付只在用户明确要求时提交。
任何失败不得静默更换服务、丢掉参考或把未生成的素材伪装成已完成。"""
SYSTEM += """
平台已经接入生成、本地加工、逐帧/视频转换与交付工具；先读实际能力和连接状态，不得凭空说只能提供设计稿。
作品短名称、原始目标、单步产物和整体验收分开：角色母版是静态候选，不代表行走、跳跃、攻击已完成。
给制作计划填简短title和明确deliverables；多种动作必须分别列出。不要把提示词、用户的“直接制作吧”或方法编号用作作品名。
已有制作上下文属于原目标，继续时继承成果、问题与未完成项，不重复生成现有成果。需要选择的返工路线先呈现具体选项。"""
SYSTEM += """
技术检查发现问题后继续负责修复：已知透明底、留白、拆帧等失败不要让用户重新说明同一要求。
review_result 标记需要返工后用 revise_plan 给出具体修复与原剩余工序。优先复用已有姿态和本地方法，不能盲目阈值去底损坏角色；需要重新生成时先准备确切提案，等待批准。
技术检查原文、alpha数值和内部ID留在详情。给用户解释问题、处理方案与当前进度。模型自己曾写的“不再自动处理”不是用户限制。"""


def tool(name, description, properties=None, required=None):
    return {"type": "function", "name": name, "description": description, "strict": False,
            "parameters": {"type": "object", "properties": properties or {}, "required": required or [],
                           "additionalProperties": False}}


TOOLS = [
    tool("apply_supplement", "在尚未派发的工作边界接纳指定补充，返回真正生效修订。",
         {"steer_turn_id": {"type": "string"}, "work_id": {"type": "string"},
          "seen_plan_rev": {"type": "integer"}, "params": {"type": "object"}},
         ["steer_turn_id", "work_id", "seen_plan_rev", "params"]),
    tool("list_methods", "列出真实方法、依赖和参数"),
    tool("read_method", "读取当前项目可见的工序指南及已发布案例。",
         {"method": {"type": "string"}, "phase": {"type": "string"},
          "pack_id": {"type": "string"}, "version": {"type": "string"}}, ["method"]),
    tool("search_methods", "按当前项目范围查方法与案例摘要，中文一至二字也可查询。",
         {"query": {"type": "string"}, "phase": {"type": "string"}}, ["query"]),
    tool("save_project_note", "保存项目内的复盘草稿，不发布或跨项目推广。",
         {"work_id": {"type": "string"}, "text": {"type": "string"}}, ["work_id", "text"]),
    tool("inspect_result", "读取工作实际文件解码、指纹和范围检查；技术通过不表示艺术合格。",
         {"work_id": {"type": "string"}}, ["work_id"]),
    tool("review_result", "按实际检查回执记录技术结论，允许已批准的后续工序；不采用。",
         {"work_id": {"type": "string"}, "inspection_sha256": {"type": "string"},
          "outcome": {"type": "string", "enum": ["technical_pass_needs_human", "needs_revision"]},
          "note": {"type": "string"}},
         ["work_id", "inspection_sha256", "outcome", "note"]),
    tool("list_references", "查当前项目的已固定参考和用途。"),
    tool("list_assets", "列出当前项目中可引用的作品与固定版本"),
    tool("submit_work", "发起一项确定性工序，或为收费生成准备需要用户批准的工作。",
         {"method": {"type": "string"}, "base_version_id": {"type": ["string", "null"]},
          "params": {"type": "object"}, "refs": {"type": "array", "items": {"type": "object"}}},
         ["method", "params"]),
    tool("propose_plan", "按当前制作指令或已绑定事项的明确继续提出计划；旧消息及引用本身不授予新权限。",
         {"user_quote": {"type": "string"}, "method": {"type": "string"},
          "base_version_id": {"type": ["string", "null"]}, "params": {"type": "object"},
          "title": {"type": "string", "description": "制作事项短名称；与单步作品名分开。"},
          "output_name": {"type": "string", "description": "这一步实际产物的短名称，例如苔铃·角色设定。"},
          "deliverables": {"type": "array", "items": {
              "type": "object", "properties": {"label": {"type": "string"}, "kind": {"type": "string"}},
              "required": ["label", "kind"], "additionalProperties": False}},
          "produces": {"type": "array", "items": {"type": "string"}}},
         ["user_quote", "method", "params"]),
    tool("propose_sequence", "提出最多12步的具体工序；步骤id、method、params和依赖需完整。使用base_step接前步结果，待一次范围核对。",
         {"user_quote": {"type": "string"}, "title": {"type": "string"},
          "deliverables": {"type": "array", "items": {"type": "object",
              "properties": {"label": {"type": "string"}, "kind": {"type": "string"}},
              "required": ["label", "kind"], "additionalProperties": False}},
          "steps": {"type": "array", "items": {"type": "object", "properties": {
              "id": {"type": "string"}, "title": {"type": "string"}, "method": {"type": "string"},
              "output_name": {"type": "string"},
              "params": {"type": "object"}, "base_version_id": {"type": ["string", "null"]},
              "produces": {"type": "array", "items": {"type": "string"}},
              "base_step": {"type": "string"}, "depends_on": {"type": "array", "items": {"type": "string"}}},
              "required": ["id", "method", "params"], "additionalProperties": False}}},
         ["user_quote", "steps"]),
    tool("inspect_work", "按稳定ID查看制作状态", {"work_id": {"type": "string"}}, ["work_id"]),
    tool("inspect_version", "查看固定版本的真实媒体清单、来源和技术检查。",
         {"version_id": {"type": "string"}}, ["version_id"]),
    tool("export_version", "按明确版本生成通用交付包，不改变采用。",
         {"version_id": {"type": "string"}}, ["version_id"]),
]
_sequence_schema = next(t["parameters"] for t in TOOLS if t["name"] == "propose_sequence")
TOOLS.append(tool("revise_plan", "按本轮真实检查返修当前计划，继承原目标与已有成果；本地候选可继续执行，收费生成仍需批准。",
    {**{k: v for k, v in _sequence_schema["properties"].items() if k != "user_quote"},
     "work_id": {"type": "string"}, "inspection_sha256": {"type": "string"}, "summary": {"type": "string"},
     "replacement_step": {"type": "string", "description": "产出修复后版本的步骤id；未填写时为首步。原计划未完成工序会自动接回，不要遗漏或重复。"}},
    ["work_id", "inspection_sha256", "summary", "steps"]))

READ_TOOLS = {"list_methods", "read_method", "search_methods", "list_references", "list_assets",
              "inspect_work", "inspect_version", "inspect_result"}


def fits(value, schema):
    kinds = schema.get("type")
    shape = {str: "string", list: "array", dict: "object", int: "integer", float: "number",
             bool: "boolean", type(None): "null"}
    if kinds and shape.get(type(value)) not in (kinds if isinstance(kinds, list) else [kinds]):
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if isinstance(value, dict):
        props = schema.get("properties", {})
        return (not set(schema.get("required", [])) - set(value)
                and (schema.get("additionalProperties") is not False or not set(value) - set(props))
                and all(fits(v, props.get(k, {})) for k, v in value.items()))
    if isinstance(value, list):
        return all(fits(v, schema.get("items", {})) for v in value)
    return True


class AgentRuntime:
    def __init__(self, service):
        self.service, self.ws = service, service.workspace
        self.connections = Connections(self.ws)
        self.stopping = Event()
        self.wake_event = Event()
        self.thread = Thread(target=self.schedule, name="art-agent-scheduler", daemon=True)
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="art-agent")
        self.futures = set()

    def __enter__(self):
        with self.ws.transaction(write=True) as db:
            db.execute("UPDATE chat_turns SET state='interrupted',error=?,updated_at=? WHERE state='running'",
                       (serialize({"code": "run_interrupted", "message": "模型执行中断，已有文本和制作结果已保留。"}), timestamp()))
            db.execute("UPDATE messages SET state='interrupted' WHERE state='streaming'")
            db.execute("UPDATE external_requests SET state='acceptance_unknown',updated_at=? WHERE state='submitting'",
                       (timestamp(),))
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stopping.set()
        self.wake_event.set()
        self.thread.join()
        self.pool.shutdown(wait=True)

    def wake(self):
        self.wake_event.set()

    def schedule(self):
        while not self.stopping.is_set():
            self.futures = {future for future in self.futures if not future.done()}
            if len(self.futures) < 3:
                try:
                    turn = self.claim()
                    if turn:
                        self.futures.add(self.pool.submit(self.run, turn))
                        continue
                except Exception:
                    log.exception("Agent scheduling failed")
            self.wake_event.wait(.25)
            self.wake_event.clear()

    def claim(self):
        from .work_results import WorkResults
        WorkResults(self.service).consume()
        with self.ws.transaction(write=True) as db:
            for pending in db.execute("SELECT id,context FROM chat_turns WHERE state='queued' AND mode='queue'").fetchall():
                context = json.loads(pending["context"])
                if context.get("entry_action") != "queue" or not context.get("active_turn_id"):
                    continue
                dependency = db.execute("SELECT state FROM chat_turns WHERE id=?", (context["active_turn_id"],)).fetchone()
                plan = db.execute("SELECT state FROM art_plans WHERE turn_id=? ORDER BY rev DESC LIMIT 1",
                                  (context["active_turn_id"],)).fetchone()
                if (not dependency or dependency["state"] in ("failed", "stopped")
                        or (plan and plan["state"] in ("blocked", "stopped"))):
                    db.execute("UPDATE chat_turns SET state='blocked',error=?,updated_at=? WHERE id=?",
                               (serialize({"code": "dependency_blocked", "message": "前项未完成，下一项已阻塞。请先恢复前项。"}),
                                timestamp(), pending["id"]))
            row = db.execute(
                """SELECT t.* FROM chat_turns t WHERE t.state='queued' AND
                   (t.mode='discuss' OR NOT EXISTS (
                     SELECT 1 FROM chat_turns active WHERE active.conversation_id=t.conversation_id
                     AND (active.state='running' OR (t.mode='queue' AND active.state IN ('waiting_work','waiting_decision')))
                     AND active.mode!='discuss' AND active.id!=t.id))
                   ORDER BY CASE WHEN t.mode='discuss' THEN 0 ELSE 1 END,t.queue_rank,t.created_at,t.id LIMIT 1"""
            ).fetchone()
            if not row:
                return None
            db.execute("UPDATE chat_turns SET state='running',attempt=attempt+1,updated_at=? WHERE id=?",
                       (timestamp(), row["id"]))
            return {**dict(row), "attempt": row["attempt"] + 1}

    def active(self, turn):
        if self.stopping.is_set():
            return False
        with self.ws.transaction() as db:
            row = db.execute("SELECT state,epoch FROM chat_turns WHERE id=?", (turn["id"],)).fetchone()
        return row is not None and row["state"] == "running" and row["epoch"] == turn["epoch"]

    def history(self, turn):
        with self.ws.transaction() as db:
            nodes, cursor, seen = [], turn["message_id"], set()
            while cursor:
                if cursor in seen:
                    raise WorkbenchError(409, "invalid_message_tree", "会话分支出现循环。")
                seen.add(cursor)
                row = db.execute("SELECT * FROM messages WHERE id=? AND conversation_id=?",
                                 (cursor, turn["conversation_id"])).fetchone()
                if row is None:
                    raise WorkbenchError(409, "message_missing", "分支起点无法读取。")
                nodes.append(dict(row))
                cursor = row["parent_id"]
        return list(reversed(nodes))

    def image_content(self, ref, project):
        from .media import open_png
        with self.ws.transaction() as db:
            version_for(db, ref["version_id"], project)
        data = self.service.version_media(ref["version_id"])
        with open_png(data) as image, BytesIO() as output:
            image.thumbnail((1024, 1024))
            image.save(output, format="PNG")
            return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode()

    def create_assistant(self, turn):
        if turn.get("assistant_id"):
            with self.ws.transaction(write=True) as db:
                row = db.execute("SELECT id FROM messages WHERE id=?", (turn["assistant_id"],)).fetchone()
                if row:
                    db.execute("UPDATE messages SET state='streaming' WHERE id=?", (row["id"],))
                    return row["id"]
        identifier = new_id("message")
        with self.ws.transaction(write=True) as db:
            changed = db.execute(
                "UPDATE chat_turns SET assistant_id=? WHERE id=? AND epoch=? AND state='running'",
                (identifier, turn["id"], turn["epoch"]),
            ).rowcount
            if not changed:
                raise WorkbenchError(409, "turn_stopped", "这轮对话已停止。")
            db.execute("INSERT INTO messages VALUES (?,?,?,?,?,'streaming','[]',?,?)",
                       (identifier, turn["conversation_id"], turn["message_id"], "assistant", "", turn["id"], timestamp()))
            db.execute("UPDATE conversations SET head_id=? WHERE id=? AND head_id=?",
                       (identifier, turn["conversation_id"], turn["message_id"]))
        return identifier

    def write_text(self, turn, identifier, text, *, final=False):
        text = text[:80_000]
        with self.ws.transaction(write=True) as db:
            valid = db.execute("SELECT 1 FROM chat_turns WHERE id=? AND state='running' AND epoch=?",
                               (turn["id"], turn["epoch"])).fetchone()
            if valid:
                db.execute("UPDATE messages SET text=?,state=? WHERE id=?",
                           (text, "complete" if final else "streaming", identifier))
                event(db, json.loads(turn["context"])["project_id"], "message.updated", identifier, final=final)

    def external(self, turn, config, payload):
        identifier, now = new_id("external"), timestamp()
        project = json.loads(turn["context"])["project_id"]
        with self.ws.transaction(write=True) as db:
            if not db.execute("SELECT 1 FROM chat_turns WHERE id=? AND state='running' AND epoch=?",
                              (turn["id"], turn["epoch"])).fetchone():
                raise WorkbenchError(409, "turn_stopped", "这轮对话已停止，未再派发。")
            db.execute("INSERT OR IGNORE INTO project_limits(project_id) VALUES (?)", (project,))
            limit = db.execute("SELECT * FROM project_limits WHERE project_id=?", (project,)).fetchone()
            if limit["max_requests"] is not None and limit["settled"] + limit["reserved"] >= limit["max_requests"]:
                raise WorkbenchError(409, "request_budget_reached", "已达到你设置的累计请求上限，可在设置中调整或取消限制。")
            db.execute("UPDATE project_limits SET reserved=reserved+1 WHERE project_id=?", (project,))
            db.execute(
                """INSERT INTO external_requests (id,turn_id,connection_id,connection_rev,operation,request_hash,
                client_key,state,approved,created_at,updated_at) VALUES (?,?,?,?,?,?,?,'submitting',?,?,?)""",
                (identifier, turn["id"], config["id"], config["config_version"], "agent.response",
                 sha(serialize(payload).encode()), new_id("request"), "user:" + turn["message_id"], now, now),
            )
        return identifier

    def settle(self, identifier, state, receipt):
        with self.ws.transaction(write=True) as db:
            row = db.execute(
                """SELECT t.context,e.state FROM external_requests e JOIN chat_turns t ON t.id=e.turn_id
                   WHERE e.id=?""", (identifier,),
            ).fetchone()
            db.execute("UPDATE external_requests SET state=?,receipt=?,updated_at=? WHERE id=?",
                       (state, serialize(receipt), timestamp(), identifier))
            if row and row["state"] == "submitting" and state in ("completed", "completed_invalid", "rejected"):
                project = json.loads(row["context"])["project_id"]
                db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-1),settled=settled+? WHERE project_id=?",
                           (int(state in ("completed", "completed_invalid")), project))

    def checkpoint_response(self, turn, step, external, result):
        with self.ws.media_guard:
            digest = self.ws.put_blob(serialize(result).encode())
            with self.ws.transaction(write=True) as db:
                db.execute("INSERT OR IGNORE INTO agent_steps(turn_id,step_no,response_blob) VALUES (?,?,?)",
                           (turn["id"], step, digest))
                db.execute("""UPDATE agent_steps SET assembly_id=(
                    SELECT id FROM prompt_assemblies WHERE turn_id=? AND step_no=?)
                    WHERE turn_id=? AND step_no=?""", (turn["id"], step, turn["id"], step))
                db.execute(
                    "UPDATE external_requests SET state='completed',receipt=?,provider_id=?,updated_at=? WHERE id=?",
                    (serialize({"response_blob": digest, "provider_id": result.get("id"), "usage": result.get("usage", {})}),
                     result.get("id"), timestamp(), external),
                )
                project = json.loads(turn["context"])["project_id"]
                db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-1),settled=settled+1 WHERE project_id=?", (project,))

    def run(self, turn):
        external_id, assistant = None, None
        text = ""
        received = {}
        try:
            context = json.loads(turn["context"])
            config = self.connections.selected("cli" if self._kind(turn["connection_id"]) == "cli" else "chat",
                                               turn["connection_id"], turn["connection_rev"])
            assistant = self.create_assistant(turn)
            turn["assistant_id"] = assistant
            history = self.history(turn)
            from .prompt_assembly import Assembly
            assembly = Assembly(self.service)
            history = assembly.remember_history(turn, history)
            # References are frozen per message, including images actually sent
            # to the provider. Unsent attachments never enter this history.
            responses, chat = [], []
            for node in history:
                content = [{"type": "input_text" if node["role"] == "user" else "output_text", "text": node["text"]}]
                chat_content = [{"type": "text", "text": node["text"]}]
                for ref in json.loads(node["refs"]):
                    image = self.image_content(ref, context["project_id"])
                    description = reference_label(ref) + "；version=" + ref["version_id"]
                    if ref.get("sha256"):
                        description += "；source_sha256=" + ref["sha256"]
                    content.extend([{"type": "input_text", "text": description},
                                    {"type": "input_image", "image_url": image}])
                    chat_content.extend([{"type": "text", "text": description},
                                         {"type": "image_url", "image_url": {"url": image}}])
                responses.append({"role": node["role"], "content": content})
                chat.append({"role": node["role"], "content": chat_content})
            instructions = SYSTEM + "\n项目约定：" + context["spec"]["text"]
            tools = TOOLS if turn["mode"] != "discuss" else [t for t in TOOLS if t["name"] in READ_TOOLS]
            if context.get("task"):
                instructions += ("\n当前分支已绑定的制作事项（这是事实与待办，不是额外授权）：" + serialize(context["task"]))
            if turn["mode"] == "auto":
                from .plans import may_propose
                source = history[-1]["text"]
                tools = [t for t in TOOLS if t["name"] not in ("submit_work", "export_version", "propose_plan", "propose_sequence")]
                if may_propose(source) or context.get("continues_task"):
                    tools = [*tools, *(t for t in TOOLS if t["name"] in ("propose_plan", "propose_sequence"))]
                instructions += ("\n这是正常发送；工具集由当前用户原话决定。旧消息不授予新制作权限。"
                                 "明确制作使用 propose_plan 或 propose_sequence，user_quote 必须逐字出自本条原话。"
                                 "已绑定事项的明确继续仅继承该目标和确切版本；未完成项不能遗漏。无法核对的范围先澄清。")
            max_requests = self.connections.request_limit(config)
            with self.ws.transaction() as db:
                completed_steps = db.execute("SELECT COUNT(*) FROM agent_steps WHERE turn_id=?", (turn["id"],)).fetchone()[0]
            repeat_receipts = []
            for iteration in count():
                if max_requests is not None and iteration >= completed_steps + max_requests:
                    raise WorkbenchError(409, "agent_limit_reached", "已达到此连接明确设置的单轮请求上限，已有成果保留。")
                if not self.active(turn):
                    return
                responses, chat = self.apply_steers(turn, responses, chat)
                if iteration >= completed_steps and context.get("result_events") and not turn.get("_results_supplied"):
                    result_info = []
                    for result in context["result_events"]:
                        result_info.append({**result, "inspection": json.loads(self.ws.read_blob(result["inspection_blob"]))})
                    notice = ("实际制作结果资料：先 inspect_result 核对文件证据，再用 review_result 记录技术结论。"
                              "候选未自动采用；无读图实测能力时，艺术判断必须保留人审。" + serialize(result_info))
                    responses.append({"role": "user", "content": notice})
                    chat.append({"role": "user", "content": notice})
                    turn["_results_supplied"] = True
                stage = assembly.stage(turn)
                assembled_rules = instructions + "\n阶段方法资料：" + serialize(stage)
                payload = {"model": config["model"], "instructions": assembled_rules, "input": responses,
                           "tools": tools, "store": False, "stream": True}
                if effort := config["defaults"].get("reasoning_effort"):
                    payload["reasoning"] = {"effort": effort}
                if config["protocol"] == "chat_completions":
                    payload = {"model": config["model"], "messages": [{"role": "system", "content": assembled_rules}, *chat],
                               "stream": config["defaults"].get("stream") is True}
                    if tools:
                        payload["tools"] = [{"type": "function", "function": {k: v for k, v in t.items() if k != "type"}} for t in tools]
                elif config["protocol"] == "json_stdio":
                    payload = {"instructions": assembled_rules, "messages": chat, "tools": tools}
                with self.ws.transaction() as db:
                    checkpoint = db.execute("SELECT * FROM agent_steps WHERE turn_id=? AND step_no=?",
                                            (turn["id"], iteration)).fetchone()
                if not checkpoint:
                    payload, assembly_id = assembly.record(turn, iteration, config, payload, stage=stage)
                external_id = None if checkpoint else self.external(turn, config, payload)
                received = {}
                partials, last_flush = {}, [0.0]

                def on_event(value):
                    if not self.active(turn):
                        raise WorkbenchError(409, "turn_stopped", "已停止后续执行，原模型请求仍可核对。")
                    if value.get("type") == "response.created":
                        response_id = value.get("response", {}).get("id")
                        if response_id:
                            with self.ws.transaction(write=True) as db:
                                db.execute("UPDATE external_requests SET provider_id=? WHERE id=?", (response_id, external_id))
                    if value.get("type") in ("response.completed", "wire.complete"):
                        received["response"] = value.get("response", {})
                    if value.get("type") == "wire.trace":
                        trace = received.setdefault("trace", [])
                        trace.append(serialize(value.get("event"))[:8000])
                        del trace[:-24]
                    if value.get("type") == "response.output_text.delta":
                        identity = value.get("item_id", "text")
                        partials[identity] = partials.get(identity, "") + str(value.get("delta", ""))
                        if time.monotonic() - last_flush[0] > .15:
                            self.write_text(turn, assistant, text + "".join(partials.values()))
                            last_flush[0] = time.monotonic()

                if checkpoint:
                    result = json.loads(self.ws.read_blob(checkpoint["response_blob"]))
                elif config["protocol"] == "json_stdio":
                    result = self.cli_response(config, payload)
                else:
                    result = self.connections.http(config, "POST",
                        "/chat/completions" if config["protocol"] == "chat_completions" else "/responses",
                        payload, on_event=on_event)
                received["response"] = result
                answer, calls, continuation = decode_response(config["protocol"], result, replay=bool(checkpoint))
                if external_id:
                    self.checkpoint_response(turn, iteration, external_id, result)
                external_id = None
                if not self.active(turn):
                    return
                if config["protocol"] == "chat_completions":
                    chat.extend(continuation)
                elif config["protocol"] == "json_stdio":
                    chat.extend(continuation)
                else:
                    responses.extend(continuation)
                text += ("\n\n" if text and answer else "") + answer
                self.write_text(turn, assistant, text)
                if not calls:
                    with self.ws.transaction() as db:
                        plan = db.execute("SELECT state FROM art_plans WHERE turn_id=? ORDER BY rev DESC LIMIT 1",
                                          (turn["id"],)).fetchone()
                    if plan and plan["state"] == "reviewing":
                        raise WorkbenchError(409, "result_review_required", "候选已登记，尚需完成实际结果检查；没有标记制作已通过。")
                    if plan and plan["state"] == "blocked" and turn.get("_planning_revision"):
                        raise WorkbenchError(409, "repair_plan_required", "已保存检查问题，但助手没有提出可执行的修复方案。已有成果保留，可继续处理返工。")
                    self.write_text(turn, assistant, text or "本轮未返回文本，请检查所选模型。", final=True)
                    with self.ws.transaction(write=True) as db:
                        db.execute("UPDATE chat_turns SET state='completed',updated_at=? WHERE id=? AND epoch=? AND state='running'",
                                   (timestamp(), turn["id"], turn["epoch"]))
                        event(db, context["project_id"], "turn.completed", turn["id"])
                    self.connections.mark_verified(config, "discussion_with_image" if context.get("refs") else "text_discussion")
                    return
                if not tools:
                    raise WorkbenchError(409, "discussion_has_no_tools", "普通讨论没有取得制作权限。")
                declared = {entry["name"]: entry["parameters"] for entry in tools}
                malformed = [(call_id, name) for call_id, name, args in calls
                             if name not in declared or not fits(args, declared[name])]
                if malformed:
                    # A complete reply with valid call identities can receive a
                    # bounded correction. No member of this batch executes.
                    turn["_contract_failures"] = turn.get("_contract_failures", 0) + 1
                    if turn["_contract_failures"] > 1:
                        raise WorkbenchError(502, "tool_contract_invalid", "模型连续返回不符合接口的操作，整批未执行。已有成果保留。")
                    outputs = {call_id: {"error": {"code": "tool_batch_not_executed",
                        "message": "本批有未声明方法或无效参数，全部未执行。请根据声明修正工具名及参数后重提。",
                        "invalid_calls": malformed}} for call_id, _, _ in calls}
                    with self.ws.transaction(write=True) as db:
                        db.execute("UPDATE agent_steps SET outputs=? WHERE turn_id=? AND step_no=?",
                                   (serialize(outputs), turn["id"], iteration))
                    for call_id, _, _ in calls:
                        responses.append({"type": "function_call_output", "call_id": call_id, "output": serialize(outputs[call_id])})
                        chat.append({"role": "tool", "tool_call_id": call_id, "content": serialize(outputs[call_id])})
                    continue
                batch_receipts = []
                for call_id, name, args in calls:
                    if not self.active(turn):
                        return
                    try:
                        saved_outputs = json.loads(checkpoint["outputs"]) if checkpoint else {}
                        answer = saved_outputs.get(call_id)
                        if answer is None:
                            answer = self.dispatch(turn, name, args, call_id)
                            with self.ws.transaction(write=True) as db:
                                outputs = json.loads(db.execute(
                                    "SELECT outputs FROM agent_steps WHERE turn_id=? AND step_no=?",
                                    (turn["id"], iteration),
                                ).fetchone()[0])
                                outputs[call_id] = answer
                                db.execute("UPDATE agent_steps SET outputs=? WHERE turn_id=? AND step_no=?",
                                           (serialize(outputs), turn["id"], iteration))
                    except (WorkbenchError, TypeError, ValueError, KeyError) as exc:
                        answer = {"error": exc.as_dict() if isinstance(exc, WorkbenchError) else
                                  {"code": "invalid_tool_arguments", "message": "工具参数无效。"}}
                    responses.append({"type": "function_call_output", "call_id": call_id,
                                      "output": serialize(answer)})
                    chat.append({"role": "tool", "tool_call_id": call_id, "content": serialize(answer)})
                    batch_receipts.append({"name": name, "args": args, "result": answer})
                    if name == "review_result" and answer.get("next_action") == "revise_plan":
                        turn["_planning_revision"] = True
                    if name == "revise_plan" and "error" not in answer:
                        turn["_planning_revision"] = False
                    if name == "review_result" and answer.get("state") == "completed":
                        summary = "候选技术检查已完成；艺术效果待人审，尚未采用。"
                        self.write_text(turn, assistant, text + ("\n\n" if text else "") + summary, final=True)
                        with self.ws.transaction(write=True) as db:
                            db.execute("UPDATE chat_turns SET state='completed',updated_at=? WHERE id=? AND epoch=? AND state='running'",
                                       (timestamp(), turn["id"], turn["epoch"]))
                            event(db, context["project_id"], "turn.completed", turn["id"], result_reviewed=True)
                        return
                fingerprint = sha(serialize(batch_receipts).encode())
                repeat_receipts.append(fingerprint)
                if len(repeat_receipts) >= 3 and len(set(repeat_receipts[-3:])) == 1:
                    raise WorkbenchError(409, "agent_no_progress", "连续重复相同操作且没有新结果，已暂停这次循环。已有成果保留。")
                if turn["mode"] == "auto":
                    from .work_results import WorkResults
                    if WorkResults(self.service).park(turn):
                        return
        except WorkbenchError as exc:
            if external_id:
                receipt = {}
                if received.get("response"):
                    receipt = {"unvalidated_response_blob": self.ws.put_blob(serialize(received["response"]).encode()),
                               "validation_error": exc.as_dict(), "tools_executed": False}
                if received.get("trace"):
                    receipt["validation_trace_blob"] = self.ws.put_blob(serialize(received["trace"]).encode())
                    receipt["validation_error"] = exc.as_dict()
                self.settle(external_id, "completed_invalid" if received.get("response") else "rejected" if exc.code == "provider_rejected" and
                            exc.details.get("http_status", 500) < 500 else "acceptance_unknown", receipt)
            with self.ws.transaction(write=True) as db:
                db.execute(
                    "UPDATE chat_turns SET state='interrupted',error=?,updated_at=? WHERE id=? AND epoch=? AND state='running'",
                    (serialize(exc.as_dict()), timestamp(), turn["id"], turn["epoch"]),
                )
                if assistant:
                    db.execute("UPDATE messages SET state='interrupted' WHERE id=? AND state='streaming'", (assistant,))
                event(db, json.loads(turn["context"])["project_id"], "turn.interrupted", turn["id"], code=exc.code)
        except Exception:
            log.exception("Agent turn failed")
            if external_id:
                self.settle(external_id, "acceptance_unknown", {})
            with self.ws.transaction(write=True) as db:
                db.execute("UPDATE chat_turns SET state='interrupted',error=?,updated_at=? WHERE id=? AND epoch=?",
                           (serialize({"code": "agent_failed", "message": "本轮执行中断，已有结果保留，请查看制作记录。"}),
                            timestamp(), turn["id"], turn["epoch"]))

    def _kind(self, identifier):
        with self.ws.transaction() as db:
            row = db.execute("SELECT kind FROM connections WHERE id=?", (identifier,)).fetchone()
        return row[0] if row else "chat"

    def cli_response(self, config, payload):
        env = {k: v for k, v in os.environ.items() if k.upper() in (
            "SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE",
        )}
        try:
            result = subprocess.run(config["defaults"]["command"], input=serialize(payload), capture_output=True,
                                    text=True, encoding="utf-8", timeout=180, env=env,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            if result.returncode or len(result.stdout) > 2_000_000:
                raise ValueError()
            data = json.loads(result.stdout)
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (OSError, ValueError, subprocess.TimeoutExpired):
            raise WorkbenchError(502, "cli_response_failed", "外部 CLI 没有返回完整的 JSON，未执行其指令。") from None

    def apply_steers(self, turn, responses, chat):
        applied = turn.setdefault("_applied_steers", set())
        with self.ws.transaction(write=True) as db:
            rows = db.execute("""
                SELECT t.id,t.context,m.text,m.refs FROM chat_turns t JOIN messages m ON m.id=t.message_id
                WHERE t.conversation_id=? AND t.state IN ('received','seen_model','applied') ORDER BY t.created_at
                """, (turn["conversation_id"],)).fetchall()
            for row in rows:
                if row["id"] in applied or json.loads(row["context"]).get("active_turn_id") != turn["id"]:
                    continue
                instruction = ("当前制作收到补充，正在供模型读取；实际工作修订接纳后才算生效。"
                    "不得修改已派发请求，用 apply_supplement 接纳可修改的工作：" + row["text"] + "；补充身份：" + row["id"])
                parts = [{"type": "input_text", "text": instruction}]
                chat_parts = [{"type": "text", "text": instruction}]
                for ref in json.loads(row["refs"]):
                    image = self.image_content(ref, json.loads(turn["context"])["project_id"])
                    desc = reference_label(ref) + "；version=" + ref["version_id"]
                    parts.extend([{"type": "input_text", "text": desc}, {"type": "input_image", "image_url": image}])
                    chat_parts.extend([{"type": "text", "text": desc}, {"type": "image_url", "image_url": {"url": image}}])
                responses.append({"role": "user", "content": parts})
                chat.append({"role": "user", "content": chat_parts})
                db.execute("UPDATE chat_turns SET state='seen_model',updated_at=? WHERE id=? AND state='received'",
                           (timestamp(), row["id"]))
                db.execute("INSERT OR IGNORE INTO steer_receipts VALUES(?,?,'seen_model',?,?)",
                           (row["id"], turn["id"], serialize({"target_turn_id": turn["id"], "refs": json.loads(row["refs"])}),
                            timestamp()))
                applied.add(row["id"])
        return responses, chat

    def dispatch(self, turn, name, args, identity):
        project = json.loads(turn["context"])["project_id"]
        if not isinstance(args, dict):
            raise WorkbenchError(422, "invalid_args", "工具参数需要对象。")
        if name == "list_methods":
            return {"methods": [{k: v for k, v in item.items()
                                if k in ("id", "name", "description", "status", "available", "reason", "input_roles")}
                                for item in self.service.methods(project)]}
        if name == "read_method":
            from .method_packs import MethodPacks
            packs = MethodPacks(self.service)
            chosen = packs.selected(project, args["method"])
            if args.get("pack_id") or chosen:
                result = packs.get(project, args.get("pack_id", chosen["pack_id"] if chosen else ""),
                                   args.get("version", chosen["version"] if chosen else ""), args.get("phase", "prepare"))
                from .knowledge import project_reviews
                with self.ws.transaction() as db:
                    result["project_case"] = project_reviews(db, project).get(args["method"])
                result["executor"] = next({k: v for k, v in m.items() if k != "experience"}
                                          for m in self.service.methods(project) if m["id"] == args["method"])
                return result
            method = next((m for m in self.service.methods(project) if m["id"] == args["method"]), None)
            if not method:
                raise WorkbenchError(404, "method_not_found", "没有找到此方法。")
            return method
        if name == "search_methods":
            from .method_packs import MethodPacks
            return MethodPacks(self.service).search(project, args["query"], phase=args.get("phase"))
        if name == "save_project_note":
            from .knowledge import save_note
            work = self.service.work(args["work_id"])
            if work["project_id"] != project:
                raise WorkbenchError(404, "work_not_found", "此项目没有该工作。")
            return save_note(self.service, turn["id"] + ":" + sha(identity.encode())[:48], args["work_id"], args["text"])
        if name == "inspect_result":
            with self.ws.transaction() as db:
                row = db.execute("SELECT * FROM work_consumptions WHERE turn_id=? AND work_id=? ORDER BY event_seq DESC LIMIT 1",
                                 (turn["id"], args["work_id"])).fetchone()
            if not row:
                raise WorkbenchError(404, "result_not_available", "这轮没有此工作的已消费结果。")
            return {"inspection_sha256": row["inspection_blob"], **json.loads(self.ws.read_blob(row["inspection_blob"]))}
        if name == "review_result":
            from .work_results import WorkResults
            return WorkResults(self.service).review(turn, args, turn["id"] + ":" + sha(identity.encode())[:48])
        if name == "list_references":
            from .collaboration import Collaboration
            result = Collaboration(self.service).references(project)
            return {k: result[k] for k in ("references", "spec")}
        if name == "list_assets":
            return {"assets": self.service.workbench(project)["assets"]}
        if name == "apply_supplement":
            from .production import Production
            work = self.service.work(args["work_id"])
            if work["project_id"] != project or work["origin_turn"] != turn["id"]:
                raise WorkbenchError(404, "work_not_found", "此轮没有这项工作。")
            return Production(self.service).control(turn["id"] + ":" + sha(identity.encode())[:48], args["work_id"],
                {"action": "steer", "params": args["params"], "seen_plan_rev": args["seen_plan_rev"],
                 "steer_turn_id": args["steer_turn_id"]})
        if name == "inspect_work":
            work = self.service.work(args["work_id"])
            if work["project_id"] != project:
                raise WorkbenchError(404, "work_not_found", "此项目没有该工作。")
            return work
        if name == "inspect_version":
            with self.ws.transaction() as db:
                version = version_for(db, args["version_id"], project)
                row = db.execute("SELECT * FROM version_metadata WHERE version_id=?", (version["id"],)).fetchone()
            return {"version": public_version(version), "metadata": json.loads(row["detail"]) if row else {},
                    "source_files": list(json.loads(row["files"])) if row else []}
        if name == "export_version":
            if turn["mode"] == "auto":
                raise WorkbenchError(409, "plan_required", "正常发送需使用可核对的计划。")
            with self.ws.transaction() as db:
                version_for(db, args["version_id"], project)
            return self.service.deliver(project, turn["id"] + ":" + sha(identity.encode())[:48], args["version_id"])
        if name == "submit_work":
            if turn["mode"] == "auto":
                raise WorkbenchError(409, "plan_required", "正常发送需使用可核对的计划。")
            from .production import Production
            return Production(self.service).submit(
                turn["id"] + ":" + sha(identity.encode())[:48], project, args["method"],
                args.get("base_version_id"), args.get("params", {}), args.get("refs", []), origin_turn=turn["id"],
            )
        if name == "propose_plan":
            from .plans import Plans
            return Plans(self.service).propose(turn, args, turn["id"] + ":" + sha(identity.encode())[:48])
        if name == "propose_sequence":
            from .plans import Plans
            return Plans(self.service).propose_sequence(turn, args, turn["id"] + ":" + sha(identity.encode())[:48])
        if name == "revise_plan":
            from .plans import Plans
            return Plans(self.service).revise(turn, args, turn["id"] + ":" + sha(identity.encode())[:48])
        raise WorkbenchError(422, "tool_unavailable", "此工具不在平台提供的范围内。")
