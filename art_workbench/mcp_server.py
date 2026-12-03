"""MCP stdio adapter for the same local production commands as UI and CLI.

Supports the 2026-07-28 per-request protocol and the 2025-11-25/2025-06-18
initialize handshake.  Protocol stdout contains JSON-RPC only.
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import re
import sys
from threading import Event, Lock
from urllib.parse import quote

from .cli import Client
from .errors import WorkbenchError
from .media import MAX_IMAGE_BYTES
from .workspace import serialize

log = logging.getLogger(__name__)
MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18")
VERSIONS = (MODERN, *LEGACY)
PREFIX = "io.modelcontextprotocol/"
MAX_LINE = 36 * 1024 * 1024
SERVER_INFO = {"name": "local-art-workbench", "version": "0.2.0", "title": "本地 2D 美术工作台"}
CAPABILITIES = {"tools": {"listChanged": False}}
ID_SCHEMA = {"type": "string", "pattern": "^[a-z]+_[a-f0-9]{32}$"}
KEY_SCHEMA = {"type": "string", "pattern": "^[A-Za-z0-9_.:-]{8,128}$"}
EPOCH_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 128}
REF_SCHEMA = {"type": "object", "properties": {
    "version_id": ID_SCHEMA, "role": {"type": "string"}, "purpose": {"type": "string"},
    "asset_id": ID_SCHEMA, "sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
    "region": {"type": "object"}, "frames": {"type": "object"}, "time": {"type": "object"},
    "priority": {"type": "integer", "minimum": 0, "maximum": 100},
}, "required": ["version_id"], "additionalProperties": False}


def object_schema(properties=None, required=None):
    properties = properties or {}
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required, "additionalProperties": False}


def _tool(name, description, properties=None, required=None, write=False):
    properties = dict(properties or {})
    required = list(properties) if required is None else list(required)
    if write:
        properties.update(command_key=KEY_SCHEMA, workspace_epoch=EPOCH_SCHEMA)
        required.extend(("command_key", "workspace_epoch"))
    return {"name": name, "description": description, "inputSchema": object_schema(properties, required),
            "annotations": {"readOnlyHint": not write, "destructiveHint": False,
                            "idempotentHint": True, "openWorldHint": name in ("art_submit", "art_control")}}


TOOLS = [
    _tool("art_workspace", "Read workspace identity before writing. Prefer detail=summary for concise method availability.",
          {"detail": {"type": "string", "enum": ["summary", "full"]}}, required=[]),
    _tool("art_projects", "List local art projects."),
    _tool("art_project", "Create a project; retry an uncertain response with the same command_key.",
          {"title": {"type": "string", "minLength": 1, "maxLength": 80}}, write=True),
    _tool("art_snapshot", "Read exact assets, versions, work and adoption revisions in a project.",
          {"project_id": ID_SCHEMA}),
    _tool("art_projects_at", "Identify possible art projects for an absolute game project directory.",
          {"game_root": {"type": "string", "minLength": 1, "maxLength": 1000}}),
    _tool("art_project_art", "Read project style, inventory, usual methods and current host binding.", {"project_id": ID_SCHEMA}),
    _tool("art_handoff", "Read a preserved work brief, exact version, annotations, method and host recorded at preparation.",
          {"handoff_id": ID_SCHEMA}),
    _tool("art_submit_handoff", "Execute a saved brief with exact method parameters. Returns the persistent work ID.",
          {"handoff_id": ID_SCHEMA, "params": {"type": "object"}, "refs": {"type": "array", "items": REF_SCHEMA, "maxItems": 260}},
          required=["handoff_id", "params"], write=True),
    _tool("art_methods", "Discover public methods, or include the selected project's own published cases.",
          {"project_id": ID_SCHEMA}, required=[]),
    _tool("art_method_stage", "Read one frozen method package phase, or search scoped summaries first.",
          {"project_id": ID_SCHEMA, "query": {"type": "string"}, "method": {"type": "string"},
           "pack_id": {"type": "string"}, "version": {"type": "string"},
           "phase": {"type": "string", "enum": ["prepare", "execute", "review", "revise"]}},
          required=["project_id"]),
    _tool("art_review", "Record a review of a fixed project version and explicit scope; does not adopt.",
          {"project_id": ID_SCHEMA, "version_id": ID_SCHEMA,
           "verdict": {"type": "string", "enum": ["adoptable", "revise", "reject"]},
           "note": {"type": "string", "minLength": 1, "maxLength": 12000}, "region": {"type": "object"}},
          required=["project_id", "version_id", "verdict", "note"], write=True),
    _tool("art_import_png", "Import PNG bytes into one project, preserving the original. No arbitrary path access.",
          {"project_id": ID_SCHEMA, "name": {"type": "string", "minLength": 1, "maxLength": 120},
           "data_base64": {"type": "string", "minLength": 1, "maxLength": ((MAX_IMAGE_BYTES + 2) // 3) * 4}},
          write=True),
    _tool("art_crop", "Submit one exact local pixel crop; returns a persistent work ID without an internal Agent.",
          {"project_id": ID_SCHEMA, "base_version_id": ID_SCHEMA,
           "rect": object_schema({k: {"type": "integer", "minimum": 0 if k in ("x", "y") else 1}
                                  for k in ("x", "y", "width", "height")})}, write=True),
    _tool("art_submit", "Submit a discovered method directly. Generative methods return a proposal requiring explicit approval.",
          {"project_id": ID_SCHEMA, "method": {"type": "string", "minLength": 1, "maxLength": 120},
           "base_version_id": {"type": ["string", "null"], "pattern": ID_SCHEMA["pattern"]},
           "params": {"type": "object"}, "refs": {"type": "array", "items": REF_SCHEMA, "maxItems": 260}},
          required=["project_id", "method", "params"], write=True),
    _tool("art_work", "Read persistent work state, plan revision, proposal and existing results.", {"work_id": ID_SCHEMA}),
    _tool("art_control", "Stop or resume local work, or steer at a checked plan boundary. Transport cancellation alone does not stop production.",
          {"work_id": ID_SCHEMA, "action": {"type": "string", "enum": ["stop", "resume", "steer"]},
           "seen_plan_rev": {"type": "integer", "minimum": 1}, "params": {"type": "object"}},
          required=["work_id", "action"], write=True),
    _tool("art_approve", "Approve ONLY the exact proposal the user explicitly authorized. Never infer approval from a general art request.",
          {"work_id": ID_SCHEMA, "proposal_hash": {"type": "string", "minLength": 1, "maxLength": 128},
           "user_confirmed": {"type": "boolean", "enum": [True]}}, write=True),
    _tool("art_adopt", "Adopt an exact version with the observed adoption revision; stale writes fail instead of overwriting.",
          {"asset_id": ID_SCHEMA, "version_id": ID_SCHEMA, "expected_rev": {"type": "integer", "minimum": 0}}, write=True),
    _tool("art_export", "Freeze a universal delivery of the exact version; does not change adoption.",
          {"project_id": ID_SCHEMA, "version_id": ID_SCHEMA}, write=True),
    _tool("art_version", "Read a fixed version. Prefer detail=summary; use full only for exact frame hashes or source links.",
          {"version_id": ID_SCHEMA, "detail": {"type": "string", "enum": ["summary", "full"]}}, required=["version_id"]),
]
BY_NAME = {tool["name"]: tool for tool in TOOLS}


class RpcError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code, self.data = code, data


def validate(schema, value, field="arguments", depth=0):
    if depth > 16:
        raise WorkbenchError(422, "invalid_tool_arguments", "工具参数嵌套过深。")
    types = schema.get("type", [])
    if isinstance(types, str):
        types = [types]
    checks = {"object": lambda v: isinstance(v, dict), "array": lambda v: isinstance(v, list),
              "string": lambda v: isinstance(v, str), "integer": lambda v: type(v) is int,
              "boolean": lambda v: type(v) is bool, "null": lambda v: v is None}
    if types and not any(checks[k](value) for k in types):
        raise WorkbenchError(422, "invalid_tool_arguments", f"{field} 类型不正确。")
    if "enum" in schema and (value not in schema["enum"]
                            or any(type(v) is bool for v in schema["enum"]) and type(value) is not bool):
        raise WorkbenchError(422, "invalid_tool_arguments", f"{field} 值不在允许范围内。")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        if set(schema.get("required", [])) - set(value):
            raise WorkbenchError(422, "invalid_tool_arguments", f"{field} 缺少必需字段。")
        if schema.get("additionalProperties") is False and set(value) - set(props):
            raise WorkbenchError(422, "invalid_tool_arguments", f"{field} 含不支持的字段。")
        for key, val in value.items():
            if key in props:
                validate(props[key], val, f"{field}.{key}", depth + 1)
    elif isinstance(value, list):
        if len(value) > schema.get("maxItems", 100_000):
            raise WorkbenchError(422, "invalid_tool_arguments", f"{field} 项目过多。")
        if "items" in schema:
            for item in value:
                validate(schema["items"], item, field + "[]", depth + 1)
    elif isinstance(value, str):
        if (len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", MAX_LINE)
                or "pattern" in schema and not re.fullmatch(schema["pattern"], value)):
            raise WorkbenchError(422, "invalid_tool_arguments", f"{field} 格式无效。")
    elif type(value) is int:
        if value < schema.get("minimum", -2**53) or value > schema.get("maximum", 2**53):
            raise WorkbenchError(422, "invalid_tool_arguments", f"{field} 超出范围。")


class ArtTools:
    def __init__(self, port):
        self.client = Client(port)

    def write(self, path, args, body, cancelled, *, method="POST", headers=None):
        boot = self.client.bootstrap()
        if args["workspace_epoch"] != boot["store_epoch"]:
            raise WorkbenchError(409, "workspace_changed", "工作区已更换；请重新读取，不会重发原命令。")
        raw = body if isinstance(body, bytes) else serialize(body).encode("utf-8")
        def send(binding):
            if cancelled.is_set():
                raise WorkbenchError(409, "request_cancelled", "MCP 请求已取消。")
            return self.client.request(path, method=method, data=raw, headers={
                "Content-Type": "application/json", **(headers or {}), "Idempotency-Key": args["command_key"],
                "X-Workbench-Token": binding["write_token"], "X-Workspace-Epoch": binding["store_epoch"],
            })
        try:
            return send(boot)
        except WorkbenchError as exc:
            if exc.code != "write_identity_expired":
                raise
        renewed = self.client.bootstrap()
        if renewed["store_epoch"] != boot["store_epoch"]:
            raise WorkbenchError(409, "workspace_changed", "工作区已更换，原命令没有重发。")
        return send(renewed)

    def call(self, name, args, cancelled):
        tool = BY_NAME.get(name)
        if tool is None:
            raise RpcError(-32602, "Unknown tool")
        try:
            validate(tool["inputSchema"], args)
            if cancelled.is_set():
                raise WorkbenchError(409, "request_cancelled", "MCP 请求已取消。")
            result = self.execute(name, args, cancelled)
            data = result if isinstance(result, dict) else {"items": result}
            return {"content": [{"type": "text", "text": serialize(data)}], "structuredContent": data, "isError": False}
        except WorkbenchError as exc:
            data = {"error": exc.as_dict()}
            if isinstance(args, dict) and args.get("command_key"):
                data["error"]["command_key"] = args["command_key"]
            return {"content": [{"type": "text", "text": serialize(data)}], "structuredContent": data, "isError": True}

    def execute(self, name, a, cancelled):
        c = self.client
        if name == "art_workspace":
            boot = c.bootstrap()
            methods = boot.get("available_methods", [])
            if a.get("detail") == "summary":
                methods = [item if isinstance(item, str) else
                           {k: item[k] for k in ("id", "name", "available", "status", "reason") if k in item} for item in methods]
            return {"workspace_epoch": boot["store_epoch"], "available_methods": methods,
                    "ui_url": c.url}
        if name == "art_projects":
            return {"projects": c.read("/api/v2/projects")}
        if name == "art_projects_at":
            return c.read("/api/v2/projects-at?root=" + quote(a["game_root"], safe=""))
        if name == "art_project_art":
            return c.read(f"/api/v2/projects/{a['project_id']}/art")
        if name == "art_handoff":
            return c.read(f"/api/v2/handoffs/{a['handoff_id']}")
        if name == "art_submit_handoff":
            return self.write(f"/api/v2/handoffs/{a['handoff_id']}/submit", a, {"params": a["params"], "refs": a.get("refs", []), "transport": "mcp"}, cancelled)
        if name == "art_methods":
            return c.read(f"/api/v2/projects/{a['project_id']}/methods" if a.get("project_id") else "/api/v2/methods")
        if name == "art_method_stage":
            from urllib.parse import urlencode
            parameters = {"project_id": a["project_id"]}
            for key, field in (("query", "q"), ("method", "method"), ("pack_id", "id"), ("version", "version"), ("phase", "phase")):
                if key in a:
                    parameters[field] = a[key]
            return c.read("/api/v2/method-packages?" + urlencode(parameters))
        if name == "art_review":
            return self.write("/api/v2/reviews", a, {k: a[k] for k in ("project_id", "version_id", "verdict", "note", "region") if k in a}, cancelled)
        if name == "art_snapshot":
            return c.read(f"/api/v2/projects/{a['project_id']}/workbench")
        if name == "art_work":
            return c.read(f"/api/v2/work-orders/{a['work_id']}")
        if name == "art_version":
            result = c.read(f"/api/v2/versions/{a['version_id']}/details")
            if a.get("detail") != "summary":
                return result
            metadata = result["metadata"]
            selected = {k: metadata[k] for k in ("kind", "method", "width", "height", "duration_ms", "playback", "anchor",
                "professional_source", "original_professional_source", "limitations", "quality_report", "production_context") if k in metadata}
            if metadata.get("refinement"):
                selected["refinement"] = {k: v for k, v in metadata["refinement"].items() if k != "unchanged_files"}
            if "frames" in metadata:
                selected["frame_count"] = len(metadata["frames"])
            for field in ("clips", "native_clips"):
                if field in metadata:
                    selected[field] = [{**{k: clip[k] for k in ("id", "name", "action", "direction", "anchor", "duration_ms", "playback") if k in clip},
                                        "frame_count": len(clip.get("frames", []))} for clip in metadata[field]]
            return {"version": result["version"], "kind": result["kind"], "metadata": selected,
                    "file_count": len(result["files"]), "details_url": c.url + f"/api/v2/versions/{a['version_id']}/details"}
        if name == "art_project":
            return self.write("/api/v2/projects", a, {"title": a["title"]}, cancelled)
        if name == "art_import_png":
            try:
                raw = base64.b64decode(a["data_base64"], validate=True)
            except (ValueError, TypeError):
                raise WorkbenchError(422, "invalid_png_encoding", "PNG 需要有效的 base64 数据。") from None
            if len(raw) > MAX_IMAGE_BYTES:
                raise WorkbenchError(413, "image_too_large", "PNG 超过 24 MiB。")
            return self.write(f"/api/v2/projects/{a['project_id']}/imports", a, raw, cancelled,
                              headers={"Content-Type": "image/png", "X-File-Name": quote(a["name"], safe="")})
        if name == "art_crop":
            return self.write("/api/v2/work-orders", a, {
                "project_id": a["project_id"], "method": "local.crop@1",
                "base_version_id": a["base_version_id"], "rect": a["rect"],
            }, cancelled)
        if name == "art_submit":
            return self.write("/api/v2/work-orders", a, {
                "project_id": a["project_id"], "method": a["method"],
                "base_version_id": a.get("base_version_id"), "params": a["params"], "refs": a.get("refs", []),
            }, cancelled)
        if name in ("art_control", "art_approve"):
            if name == "art_approve":
                body = {"action": "approve", "proposal_hash": a["proposal_hash"]}
            else:
                body = {"action": a["action"]}
                if a["action"] == "steer":
                    if "seen_plan_rev" not in a or "params" not in a:
                        raise WorkbenchError(422, "steer_revision_required", "补充当前工作需要已观察计划版本和参数。")
                    body.update(seen_plan_rev=a["seen_plan_rev"], params=a["params"])
                elif "seen_plan_rev" in a or "params" in a:
                    raise WorkbenchError(422, "invalid_tool_arguments", "停止或继续不接受补充参数。")
            return self.write(f"/api/v2/work-orders/{a['work_id']}/control", a, body, cancelled)
        if name == "art_adopt":
            return self.write(f"/api/v2/assets/{a['asset_id']}/adoption/default", a, {"version_id": a["version_id"]},
                              cancelled, method="PUT", headers={"If-Match": f'"adopt-{a["expected_rev"]}"'})
        if name == "art_export":
            result = self.write("/api/v2/deliveries", a,
                                {"project_id": a["project_id"], "version_id": a["version_id"]}, cancelled)
            result["download_url"] = c.url + result["download_url"]
            return result
        raise RpcError(-32602, "Unknown tool")


class StdioServer:
    def __init__(self, tools, output=None):
        self.tools = tools
        self.output = output or sys.stdout
        self.lock = Lock()
        self.inflight = {}
        self.legacy_version = None
        self.initialized = False

    def emit(self, value):
        with self.lock:
            self.output.write(serialize(value) + "\n")
            self.output.flush()

    def error(self, request_id, error):
        value = {"code": error.code, "message": str(error)}
        if error.data is not None:
            value["data"] = error.data
        self.emit({"jsonrpc": "2.0", "id": request_id, "error": value})

    def dialect(self, method, params):
        meta = params.get("_meta", {})
        if not isinstance(meta, dict):
            raise RpcError(-32602, "Invalid _meta")
        if PREFIX + "protocolVersion" in meta:
            version = meta[PREFIX + "protocolVersion"]
            if version != MODERN:
                raise RpcError(-32022, "Unsupported protocol version", {"supported": list(VERSIONS), "requested": version})
            if not isinstance(meta.get(PREFIX + "clientCapabilities"), dict):
                raise RpcError(-32602, "Missing per-request clientCapabilities")
            return MODERN
        if method == "initialize":
            return "initialize"
        if method == "ping" and self.legacy_version:
            return self.legacy_version
        if not self.legacy_version or not self.initialized:
            raise RpcError(-32602, "Send modern request _meta or initialize and notifications/initialized first")
        return self.legacy_version

    def request(self, message, pool):
        if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
                or not isinstance(message.get("method"), str)):
            raise RpcError(-32600, "Invalid JSON-RPC request")
        method = message["method"]
        params = message.get("params", {})
        if not isinstance(params, dict):
            raise RpcError(-32602, "Request params must be an object")
        if "id" not in message:
            if method == "notifications/initialized" and self.legacy_version:
                self.initialized = True
            elif method == "notifications/cancelled":
                request_id = params.get("requestId")
                with self.lock:
                    flag = self.inflight.get(request_id) if type(request_id) in (str, int) else None
                if flag:
                    flag.set()
            return
        request_id = message["id"]
        if type(request_id) not in (str, int):
            raise RpcError(-32600, "Request id must be a string or integer")
        dialect = self.dialect(method, params)
        if method == "initialize":
            if self.legacy_version is not None or not isinstance(params.get("protocolVersion"), str):
                raise RpcError(-32602, "Invalid or duplicate initialization")
            version = params["protocolVersion"]
            if not isinstance(params.get("capabilities"), dict) or not isinstance(params.get("clientInfo"), dict):
                raise RpcError(-32602, "Missing initialization capabilities or clientInfo")
            self.legacy_version = version if version in LEGACY else LEGACY[0]
            self.emit({"jsonrpc": "2.0", "id": request_id, "result": {
                "protocolVersion": self.legacy_version, "capabilities": CAPABILITIES,
                "serverInfo": SERVER_INFO, "instructions": "Use art_workspace first. All writes use the same service as the UI."
            }})
            return
        with self.lock:
            if request_id in self.inflight:
                raise RpcError(-32600, "Duplicate in-flight request id")
            if len(self.inflight) >= 16:
                raise RpcError(-32603, "Too many in-flight requests")
            cancelled = Event()
            self.inflight[request_id] = cancelled
        pool.submit(self.finish, request_id, method, params, dialect, cancelled)

    def finish(self, request_id, method, params, dialect, cancelled):
        try:
            if method == "server/discover" and dialect == MODERN:
                result = {"supportedVersions": list(VERSIONS), "capabilities": CAPABILITIES,
                          "instructions": "Use persistent work IDs. Transport cancellation does not stop production.",
                          "ttlMs": 0, "cacheScope": "private"}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                if params.get("cursor") is not None:
                    raise RpcError(-32602, "Unknown tools cursor")
                result = {"tools": TOOLS}
            elif method == "tools/call":
                if (set(params) - {"name", "arguments", "_meta"}
                        or not isinstance(params.get("name"), str) or not isinstance(params.get("arguments", {}), dict)):
                    raise RpcError(-32602, "Malformed tools/call request")
                result = self.tools.call(params["name"], params.get("arguments", {}), cancelled)
            else:
                raise RpcError(-32601, "Method not found")
            if dialect == MODERN:
                result = {**result, "resultType": "complete", "_meta": {PREFIX + "serverInfo": SERVER_INFO}}
            if not cancelled.is_set():
                self.emit({"jsonrpc": "2.0", "id": request_id, "result": result})
        except RpcError as exc:
            if not cancelled.is_set():
                self.error(request_id, exc)
        except Exception:
            log.exception("MCP tool request failed")
            if not cancelled.is_set():
                self.error(request_id, RpcError(-32603, "Local tool adapter failed"))
        finally:
            with self.lock:
                self.inflight.pop(request_id, None)

    def run(self, stream=None):
        stream = stream or sys.stdin.buffer
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="art-mcp") as pool:
            while True:
                line = stream.readline(MAX_LINE + 1)
                if not line:
                    break
                if len(line) > MAX_LINE:
                    while line and not line.endswith(b"\n"):
                        line = stream.readline(MAX_LINE + 1)
                    self.error(None, RpcError(-32700, "Message exceeds 36 MiB"))
                    continue
                message = None
                try:
                    def bad_constant(value):
                        raise ValueError(value)
                    message = json.loads(line.decode("utf-8"), parse_constant=bad_constant)
                    self.request(message, pool)
                except (ValueError, UnicodeError, RecursionError):
                    self.error(None, RpcError(-32700, "Invalid UTF-8 JSON"))
                except RpcError as exc:
                    request_id = message.get("id") if isinstance(message, dict) else None
                    if request_id is None or type(request_id) in (str, int):
                        self.error(request_id, exc)
            # Closing stdin ends transport; already submitted commands retain
            # their normal persistent identity and are not auto-reissued.


def add_mcp_parser(operations, default_port, port_arg):
    parser = operations.add_parser("mcp", help="为外部 Agent 提供同一美术服务的 MCP stdio 工具")
    parser.add_argument("--port", type=port_arg, default=default_port)
    parser.set_defaults(run=lambda args: run_stdio(args.port))


def run_stdio(port):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    StdioServer(ArtTools(port)).run()
    return 0
