"""Loopback-only HTTP adapter. Domain commands are in service.py."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from mimetypes import guess_type
from pathlib import Path
import re
from secrets import compare_digest, token_urlsafe
from urllib.parse import parse_qs, unquote, urlsplit

from . import APPLICATION, API_VERSION
from .errors import WorkbenchError
from .media import CROP_METHOD, MAX_IMAGE_BYTES
from .service import ArtService, LocalWorker
from .workspace import new_id, serialize

log = logging.getLogger(__name__)
DIST = Path(__file__).parent / "web" / "dist"
HOST = "127.0.0.1"
ID = r"[a-z]+_[a-f0-9]{32}"
JSON_LIMIT = 64 * 1024


def fields(body, *names):
    if set(body) != set(names):
        raise WorkbenchError(422, "invalid_fields", "请求字段与当前操作不匹配。")


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(ID, value):
        raise WorkbenchError(422, "invalid_id", "需要有效的对象或版本标识。")
    return value


class ArtHTTPServer(ThreadingHTTPServer):
    def __init__(self, port: int, service: ArtService, worker: LocalWorker):
        self.service = service
        self.worker = worker
        self.instance = new_id("instance")
        self.write_token = token_urlsafe(32)
        super().__init__((HOST, port), Handler)

    @property
    def authority(self):
        return f"{HOST}:{self.server_port}"

    @property
    def url(self):
        return f"http://{self.authority}"


class Handler(BaseHTTPRequestHandler):
    server: ArtHTTPServer

    def setup(self):
        self.request.settimeout(20)
        super().setup()

    def log_message(self, format, *args):
        log.debug(format, *args)

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def do_PUT(self):
        self.dispatch()

    def send_bytes(self, status, body, mime, **headers):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, value):
        self.send_bytes(status, serialize(value).encode("utf-8"), "application/json; charset=utf-8")

    def read_body(self, limit):
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdecimal() or len(length) > 10:
            raise WorkbenchError(411, "length_required", "请求缺少有效的内容长度。")
        length = int(length)
        if length > limit:
            raise WorkbenchError(413, "request_too_large", "请求超出当前入口允许的大小。")
        data = self.rfile.read(length)
        if len(data) != length:
            raise WorkbenchError(400, "incomplete_request", "未收到完整的请求。")
        return data

    def json_body(self):
        if self.headers.get_content_type() != "application/json":
            raise WorkbenchError(415, "json_required", "此操作需要 JSON 请求。")

        def reject_constant(value):
            raise ValueError(value)

        try:
            result = json.loads(self.read_body(JSON_LIMIT).decode("utf-8"), parse_constant=reject_constant)
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise WorkbenchError(400, "invalid_json", "请求不是可读取的 JSON。") from exc
        if not isinstance(result, dict):
            raise WorkbenchError(400, "invalid_json", "请求需要 JSON 对象。")
        return result

    def guard(self):
        origin = self.headers.get("Origin")
        if (
            self.headers.get("Host") != self.server.authority
            or (origin is not None and origin != self.server.url)
            or self.headers.get("Sec-Fetch-Site") == "cross-site"
        ):
            raise WorkbenchError(403, "local_only", "请从本机美术工作台打开。")
        if self.command != "GET":
            token = self.headers.get("X-Workbench-Token", "")
            if not compare_digest(token.encode(), self.server.write_token.encode()):
                raise WorkbenchError(403, "write_identity_expired", "工作台已重新连接。请刷新身份后核对原提交。")
            if self.headers.get("X-Workspace-Epoch") != self.server.service.workspace.epoch:
                raise WorkbenchError(409, "workspace_changed", "工作区已更换。请从当前工作区重新读取，原提交未重发。")

    def dispatch(self):
        try:
            self.guard()
            path = urlsplit(self.path).path
            if self.command == "GET":
                self.route_read(path)
            else:
                self.route_write(path)
        except (BrokenPipeError, ConnectionResetError):
            return
        except WorkbenchError as exc:
            self.send_json(exc.status, {"error": exc.as_dict()})
        except TimeoutError:
            self.send_json(408, {"error": {"code": "request_timeout", "message": "读取请求超时。"}})
        except Exception:
            log.exception("Unhandled request failure")
            self.send_json(500, {"error": {"code": "workbench_failure", "message": "操作未完成，请查看工作区与启动终端。"}})

    def route_read(self, path):
        from .domain_http import read
        if read(self, path):
            return
        service = self.server.service
        ws = service.workspace
        if path == "/api/health":
            self.send_json(200, {"application": APPLICATION, "data_identity": ws.identity})
        elif path == "/api/v2/bootstrap":
            self.send_json(200, {
                "application": APPLICATION, "schema_version": API_VERSION, "store_epoch": ws.epoch,
                "instance": self.server.instance, "write_token": self.server.write_token,
                "available_methods": [m["id"] for m in service.methods() if m.get("status") == "available"],
                "import": {"mime_types": ["image/png", "image/jpeg", "image/webp", "video/mp4", "application/zip"], "max_bytes": 128 * 1024 * 1024},
            })
        elif path == "/api/v2/projects":
            self.send_json(200, service.projects(covers=parse_qs(urlsplit(self.path).query).get("covers") == ["1"]))
        elif match := re.fullmatch(rf"/api/v2/projects/({ID})/workbench", path):
            self.send_json(200, service.workbench(match[1]))
        elif match := re.fullmatch(rf"/api/v2/work-orders/({ID})", path):
            self.send_json(200, service.work(match[1]))
        elif match := re.fullmatch(rf"/api/v2/versions/({ID})/media", path):
            requested = parse_qs(urlsplit(self.path).query).get("preview", ["0"])[0]
            self.send_bytes(200, service.version_media(match[1], 320 if requested == "320" else 0), "image/png")
        elif match := re.fullmatch(rf"/api/v2/deliveries/({ID})/download", path):
            self.send_bytes(200, service.delivery_zip(match[1]), "application/zip",
                            Content_Disposition=f'attachment; filename="art-{match[1]}.zip"')
        elif path in ("/", "/art", "/art/") or path.startswith("/assets/"):
            self.serve_client(path)
        else:
            raise WorkbenchError(404, "not_found", "没有找到该入口。")

    def route_write(self, path):
        from .domain_http import write
        if write(self, path):
            return
        service = self.server.service
        key = self.headers.get("Idempotency-Key", "")
        if self.command == "POST" and path == "/api/v2/projects":
            body = self.json_body()
            fields(body, "title")
            self.send_json(201, service.create_project(key, body["title"]))
        elif self.command == "POST" and (match := re.fullmatch(rf"/api/v2/projects/({ID})/imports", path)):
            if self.headers.get_content_type() != "image/png":
                raise WorkbenchError(415, "unsupported_media", "当前入口接受 PNG 文件。")
            try:
                name = unquote(self.headers.get("X-File-Name", ""), errors="strict")
            except UnicodeDecodeError as exc:
                raise WorkbenchError(400, "invalid_filename", "无法读取文件名。") from exc
            self.send_json(201, service.import_png(match[1], key, name, self.read_body(MAX_IMAGE_BYTES)))
        elif self.command == "POST" and path == "/api/v2/work-orders":
            body = self.json_body()
            fields(body, "project_id", "method", "base_version_id", "rect")
            if body["method"] != CROP_METHOD:
                raise WorkbenchError(422, "method_unavailable", "此工作区尚未接入该工序。")
            result = service.crop(identifier(body["project_id"]), key, identifier(body["base_version_id"]), body["rect"])
            self.server.worker.wake()
            self.send_json(202, result)
        elif self.command == "PUT" and (match := re.fullmatch(rf"/api/v2/assets/({ID})/adoption/default", path)):
            body = self.json_body()
            fields(body, "version_id")
            expected = re.fullmatch(r'"adopt-(\d{1,15})"', self.headers.get("If-Match", ""))
            if expected is None:
                raise WorkbenchError(428, "adoption_revision_required", "请先读取当前采用版本再提交。")
            self.send_json(200, service.adopt(match[1], key, identifier(body["version_id"]), int(expected[1])))
        elif self.command == "POST" and path == "/api/v2/deliveries":
            body = self.json_body()
            fields(body, "project_id", "version_id")
            self.send_json(201, service.deliver(identifier(body["project_id"]), key, identifier(body["version_id"])))
        else:
            raise WorkbenchError(404, "not_found", "没有找到该入口。")

    def serve_client(self, path):
        dist = DIST.resolve()
        index = path in ("/", "/art", "/art/")
        target = dist / "index.html" if index else (dist / path.lstrip("/")).resolve()
        if not target.is_relative_to(dist) or not target.is_file():
            if index:
                raise WorkbenchError(503, "client_not_built", "美术服务已运行。请按 README 编译工作台界面。")
            raise WorkbenchError(404, "not_found", "没有找到这个界面资源。")
        mime = guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix == ".js":
            mime = "text/javascript"
        elif target.suffix == ".html":
            mime = "text/html; charset=utf-8"
        self.send_bytes(
            200, target.read_bytes(), mime,
            Content_Security_Policy="default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                    "img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
