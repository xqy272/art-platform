"""Structured access to the running art service without a browser."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from . import APPLICATION, API_VERSION
from .errors import WorkbenchError
from .media import CROP_METHOD, MAX_IMAGE_BYTES
from .server import HOST, ID
from .workspace import serialize, sha


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, port: int):
        self.url = f"http://{HOST}:{port}"
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def read(self, path, *, raw=False):
        return self.request(path, raw=raw)

    def request(self, path, *, method="GET", data=None, headers=None, raw=False):
        try:
            with self.opener.open(Request(self.url + path, data=data, headers=headers or {}, method=method),
                                  timeout=20) as response:
                payload = response.read()
            return payload if raw else json.loads(payload)
        except HTTPError as exc:
            with exc:
                try:
                    error = json.loads(exc.read(65536))["error"]
                    code, message = error.pop("code"), error.pop("message")
                except (KeyError, TypeError, ValueError):
                    raise WorkbenchError(exc.code, "http_error", "本地服务没有返回有效回执。") from None
            raise WorkbenchError(exc.code, code, message, **error) from None
        except (URLError, TimeoutError):
            raise WorkbenchError(503, "service_unavailable", "无法连接本地美术服务。请检查服务和端口。") from None
        except (UnicodeError, ValueError):
            raise WorkbenchError(502, "invalid_response", "端口没有返回有效的美术服务数据。") from None

    def bootstrap(self):
        boot = self.read("/api/v2/bootstrap")
        if (not isinstance(boot, dict) or boot.get("application") != APPLICATION
                or boot.get("schema_version") != API_VERSION or not boot.get("write_token") or not boot.get("store_epoch")):
            raise WorkbenchError(409, "wrong_service", "该端口上的服务不是兼容的美术工作台。")
        return boot

    def write(self, path, key, body, *, method="POST", headers=None):
        boot = self.bootstrap()
        data = body if isinstance(body, bytes) else serialize(body).encode("utf-8")

        def send(binding):
            return self.request(path, method=method, data=data, headers={
                "Content-Type": "application/json", "Idempotency-Key": key, **(headers or {}),
                "X-Workbench-Token": binding["write_token"], "X-Workspace-Epoch": binding["store_epoch"],
            })

        try:
            return send(boot)
        except WorkbenchError as exc:
            if exc.code != "write_identity_expired":
                raise
        renewed = self.bootstrap()
        if renewed["store_epoch"] != boot["store_epoch"]:
            raise WorkbenchError(409, "workspace_changed", "工作区已更换，原提交没有重发。")
        return send(renewed)


def run_cli(args):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    client = Client(args.port)
    key = (args.key or str(uuid4())) if hasattr(args, "key") else None
    try:
        result = args.action(client, args, key)
    except WorkbenchError as exc:
        error = exc.as_dict()
        if key:
            error["command_key"] = key
        print(serialize({"error": error}), file=sys.stderr)
        return 1
    if key:
        result = {**result, "command_key": key}
    print(serialize(result))
    return 0


def id_arg(value):
    if not re.fullmatch(ID, value):
        raise ValueError("需要有效的对象或版本标识")
    return value


def import_file(client, args, key):
    try:
        with args.file.open("rb") as stream:
            data = stream.read(MAX_IMAGE_BYTES + 1)
    except OSError:
        raise WorkbenchError(422, "input_not_readable", "无法读取指定图片。") from None
    if len(data) > MAX_IMAGE_BYTES:
        raise WorkbenchError(413, "image_too_large", "原图超过 24 MiB。")
    return client.write(f"/api/v2/projects/{args.project_id}/imports", key, data,
                        headers={"Content-Type": "image/png", "X-File-Name": quote(args.file.name, safe="")})


def submit_crop(client, args, key):
    return client.write("/api/v2/work-orders", key, {
        "project_id": args.project_id, "method": CROP_METHOD, "base_version_id": args.version_id,
        "rect": {field: getattr(args, field) for field in ("x", "y", "width", "height")},
    })


def submit_method(client, args, key):
    try:
        params = json.loads(args.params)
        refs = json.loads(args.refs)
    except (ValueError, TypeError):
        raise WorkbenchError(422, "invalid_parameters", "工序参数和参考需要 JSON。") from None
    return client.write("/api/v2/work-orders", key, {
        "project_id": args.project_id, "method": args.method,
        "base_version_id": args.base_version, "params": params, "refs": refs,
    })


def adopt(client, args, key):
    return client.write(f"/api/v2/assets/{args.asset_id}/adoption/default", key,
                        {"version_id": args.version_id}, method="PUT",
                        headers={"If-Match": f'"adopt-{args.expected_rev}"'})


def download(client, args, key):
    if args.output.exists():
        raise WorkbenchError(409, "output_exists", "目标文件已存在；请选择新文件名。")
    data = client.read(f"/api/v2/deliveries/{args.delivery_id}/download", raw=True)
    created = False
    try:
        with args.output.open("xb") as file:
            created = True
            file.write(data)
    except OSError:
        if created:
            args.output.unlink(missing_ok=True)
        raise WorkbenchError(422, "download_write_failed", "无法写入目标文件。请检查目录和权限。") from None
    return {"path": str(args.output), "sha256": sha(data), "bytes": len(data)}


def add_cli_parser(operations, default_port, port_arg):
    cli = operations.add_parser("cli", help="通过同一服务查询和制作，输出 JSON")
    cli.add_argument("--port", type=port_arg, default=default_port)
    cli.set_defaults(run=run_cli)
    commands = cli.add_subparsers(required=True)

    def command(name, help_text, action, *, write=False):
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(action=action)
        if write:
            sub.add_argument("--key", help="在重试时沿用同一提交标识")
        return sub

    command("methods", "列出已接入的制作方法", lambda c, a, k: c.read(
        f"/api/v2/projects/{a.project_id}/methods" if a.project_id else "/api/v2/methods",
    )).add_argument("--project-id", type=id_arg)
    stage = command("method-stage", "按项目查询方法摘要或固定阶段", lambda c, a, k: c.read(
        "/api/v2/method-packages?" + urlencode({
            "project_id": a.project_id, **{name: value for name, value in (
                ("q", a.query), ("method", a.method), ("id", a.pack_id), ("version", a.version), ("phase", a.phase)
            ) if value is not None},
        })))
    stage.add_argument("project_id", type=id_arg)
    for name in ("query", "method", "pack-id", "version", "phase"):
        stage.add_argument("--" + name)
    review = command("review", "保存固定版本的范围审阅，不自动采用", lambda c, a, k: c.write(
        "/api/v2/reviews", k, {"project_id": a.project_id, "version_id": a.version_id,
                            "verdict": a.verdict, "note": a.note, "region": json.loads(a.region)}), write=True)
    review.add_argument("project_id", type=id_arg)
    review.add_argument("version_id", type=id_arg)
    review.add_argument("verdict", choices=("adoptable", "revise", "reject"))
    review.add_argument("--note", required=True)
    review.add_argument("--region", default="{}")
    command("projects", "列出美术项目", lambda c, a, k: c.read("/api/v2/projects"))
    command("project-art", "读取项目约定、角色、清单及绑定", lambda c, a, k: c.read(
        f"/api/v2/projects/{a.project_id}/art"
    )).add_argument("project_id", type=id_arg)
    command("handoff", "读取可接续的固定工作说明", lambda c, a, k: c.read(
        f"/api/v2/handoffs/{a.handoff_id}"
    )).add_argument("handoff_id", type=id_arg)
    submit_handoff = command("submit-handoff", "登记并执行工作说明中的工序", lambda c, a, k: c.write(
        f"/api/v2/handoffs/{a.handoff_id}/submit", k, {"params": json.loads(a.params), "refs": json.loads(a.refs), "transport": "cli"}
    ), write=True)
    submit_handoff.add_argument("handoff_id", type=id_arg)
    submit_handoff.add_argument("--params", required=True)
    submit_handoff.add_argument("--refs", default="[]")
    command("snapshot", "获取项目当前制作、版本、采用和交付", lambda c, a, k: c.read(
        f"/api/v2/projects/{a.project_id}/workbench"
    )).add_argument("project_id", type=id_arg)
    command("project", "创建美术项目", lambda c, a, k: c.write(
        "/api/v2/projects", k, {"title": a.title}
    ), write=True).add_argument("title")
    incoming = command("import-png", "导入 PNG", import_file, write=True)
    incoming.add_argument("project_id", type=id_arg)
    incoming.add_argument("file", type=Path)
    crop = command("crop", "提交 PNG 裁切", submit_crop, write=True)
    crop.add_argument("project_id", type=id_arg)
    crop.add_argument("version_id", type=id_arg)
    for field in ("x", "y", "width", "height"):
        crop.add_argument(field, type=int)
    command("work", "读取制作状态", lambda c, a, k: c.read(
        f"/api/v2/work-orders/{a.work_id}"
    )).add_argument("work_id", type=id_arg)
    method = command("submit", "提交已发现的方法，生成类仍需明确批准", submit_method, write=True)
    method.add_argument("project_id", type=id_arg)
    method.add_argument("method")
    method.add_argument("--base-version", type=id_arg)
    method.add_argument("--params", default="{}", help="JSON 工序参数")
    method.add_argument("--refs", default="[]", help="固定 version_id/role 引用列表")
    control = command("control", "停止、继续或明确批准制作", lambda c, a, k: c.write(
        f"/api/v2/work-orders/{a.work_id}/control", k,
        {"action": a.action, **({"proposal_hash": a.proposal_hash} if a.proposal_hash else {})},
    ), write=True)
    control.add_argument("work_id", type=id_arg)
    control.add_argument("action", choices=("stop", "resume", "approve"))
    control.add_argument("--proposal-hash", help="明确核对提案后沿用其指纹")
    adoption = command("adopt", "按观察到的修订采用指定版本", adopt, write=True)
    adoption.add_argument("asset_id", type=id_arg)
    adoption.add_argument("version_id", type=id_arg)
    adoption.add_argument("--expected-rev", required=True, type=int)
    deliver = command("export", "为指定版本登记通用交付包", lambda c, a, k: c.write(
        "/api/v2/deliveries", k, {"project_id": a.project_id, "version_id": a.version_id}
    ), write=True)
    deliver.add_argument("project_id", type=id_arg)
    deliver.add_argument("version_id", type=id_arg)
    out = command("download", "下载已冻结的交付包", download)
    out.add_argument("delivery_id", type=id_arg)
    out.add_argument("output", type=Path)
