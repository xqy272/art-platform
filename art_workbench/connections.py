"""Versioned, user-owned provider configuration. Keys never enter public state."""
from __future__ import annotations

import json
from http.client import HTTPException
import os
from pathlib import Path
import re
import sqlite3
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .errors import WorkbenchError
from .model_wire import read_chat_stream, read_responses_stream
from .workspace import new_id, serialize, sha, timestamp

PROTOCOLS = {"chat": ("responses", "chat_completions"), "image": ("images",),
             "video": ("minimax",), "cli": ("json_stdio",)}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_url(raw):
    if not isinstance(raw, str):
        raise WorkbenchError(422, "invalid_endpoint", "连接需要 HTTPS 地址，本地服务可用 HTTP。")
    raw = raw.strip().rstrip("/")
    url = urlsplit(raw)
    if (not url.hostname or not (url.scheme == "https" or
        (url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost", "::1")))
        or url.username or url.password or url.query or url.fragment or len(raw) > 512):
        raise WorkbenchError(422, "invalid_endpoint", "地址不能包含凭据或查询参数；远程服务需要 HTTPS。")
    return raw


def public(row):
    return {
        "id": row["id"], "config_version": row["config_version"], "kind": row["kind"], "name": row["name"],
        "base_url": row["base_url"], "model": row["model"], "protocol": row["protocol"],
        "is_default": bool(row["is_default"]), "has_key": bool(row["credential_ref"]),
        "status": row["status"], "last_checked_at": row["checked_at"],
        "capabilities": json.loads(row["capabilities"]), "defaults": json.loads(row["defaults"]),
    }


def validate_config(values):
    from .service import label
    if not isinstance(values, dict):
        raise WorkbenchError(422, "invalid_connection", "需要连接配置。")
    kind = values.get("kind", values.get("type", "chat"))
    if not isinstance(kind, str) or kind not in PROTOCOLS:
        raise WorkbenchError(422, "invalid_connection", "请选择对话、图像、视频或本地 CLI 连接。")
    name = label(values.get("name"), "连接名称", 80)
    model = label(values.get("model"), "模型", 160)
    protocol = values.get("protocol", PROTOCOLS[kind][0])
    if protocol not in PROTOCOLS[kind]:
        raise WorkbenchError(422, "invalid_protocol", "此协议与连接用途不匹配。")
    base = validate_url(values.get("base_url")) if kind != "cli" else ""
    defaults = values.get("defaults", {})
    if not isinstance(defaults, dict) or len(serialize(defaults)) > 16_000:
        raise WorkbenchError(422, "invalid_connection", "默认参数格式或长度无效。")
    from .token_budget import validate_budget
    validate_budget(defaults)
    for key in ("image_edit", "stream"):
        if key in defaults and type(defaults[key]) is not bool:
            raise WorkbenchError(422, "invalid_connection", f"{key} 需要明确开启或关闭。")
    if defaults.get("max_requests") is not None and (type(defaults["max_requests"]) is not int or defaults["max_requests"] < 1):
        raise WorkbenchError(422, "invalid_connection", "单轮请求上限可留空；填写时须为正整数。")
    if kind == "cli":
        command = defaults.get("command")
        if not isinstance(command, list) or not command or any(not isinstance(s, str) or not s for s in command):
            raise WorkbenchError(422, "cli_command_required", "JSON 标准输入输出连接需要可执行文件与参数列表。")
    secret = values.get("api_key")
    if secret is not None and (not isinstance(secret, str) or len(secret) > 4096 or any(ord(c) < 32 for c in secret)):
        raise WorkbenchError(422, "invalid_key", "密钥格式无效。")
    identifier = values.get("id")
    if identifier and (not isinstance(identifier, str) or not re.fullmatch(r"connection_[a-f0-9]{32}", identifier)):
        raise WorkbenchError(422, "invalid_connection", "连接标识无效。")
    return {"kind": kind, "name": name, "model": model, "protocol": protocol,
            "base_url": base, "defaults": defaults}, identifier, secret


class Connections:
    def __init__(self, workspace):
        self.ws = workspace

    def retire_imported_request_limits(self):
        """Retire only the old importer-generated 12, never a chosen limit."""
        with self.ws.transaction() as db:
            imported = db.execute("""SELECT result FROM commands WHERE scope='connections.save'
                AND key LIKE '%:chat' AND json_valid(result)
                AND json_extract(result,'$.name')='旧工作台对话'
                AND json_extract(result,'$.config_version')=1
                AND json_extract(result,'$.defaults.max_requests')=12""").fetchall()
        changed = []
        for row in imported:
            origin = json.loads(row[0])
            identifier = origin["id"]
            with self.ws.transaction() as db:
                current = db.execute("SELECT * FROM connections WHERE id=?", (identifier,)).fetchone()
                marked = db.execute("SELECT value FROM meta WHERE key=?", ("retired_request_limit:" + identifier + ":1",)).fetchone()
            if not current or marked:
                continue
            if current["config_version"] == 1 and json.loads(current["defaults"]).get("max_requests") == 12:
                defaults = json.loads(current["defaults"])
                defaults.pop("max_requests")
                self.save("retire-imported-limit:" + identifier, {
                    **{k: current[k] for k in ("kind", "name", "base_url", "model", "protocol")},
                    "id": identifier, "config_version": 1, "defaults": defaults, "is_default": bool(current["is_default"])})
                changed.append(identifier)
            with self.ws.transaction(write=True) as db:
                db.execute("INSERT OR IGNORE INTO meta VALUES(?,?)", ("retired_request_limit:" + identifier + ":1", "12"))
                db.execute("INSERT OR IGNORE INTO meta VALUES(?,?)", ("request_limit_retirement:" + identifier + ":1",
                    serialize({"source": "legacy_import", "connection_rev": 1, "previous_limit": 12})))
        return changed

    def request_limit(self, config):
        maximum = config["defaults"].get("max_requests")
        with self.ws.transaction() as db:
            retired = db.execute("SELECT value FROM meta WHERE key=?", (
                "retired_request_limit:" + config["id"] + ":" + str(config["config_version"]),)).fetchone()
        return None if retired and maximum == int(retired[0]) else maximum

    def list(self):
        with self.ws.transaction() as db:
            result = []
            for row in db.execute("SELECT * FROM connections ORDER BY created_at,id"):
                item = public(row)
                item["has_key"] = bool(row["credential_ref"] and
                    (self.ws.root / "credentials" / row["credential_ref"]).is_file())
                result.append(item)
            return {"connections": result}

    def save(self, key, values):
        spec, identifier, secret = validate_config(values)
        kind, name, model, protocol, base, defaults = (spec[k] for k in
            ("kind", "name", "model", "protocol", "base_url", "defaults"))
        payload = {k: v for k, v in values.items() if k != "api_key"}
        payload["key_digest"] = sha(secret.encode()) if secret else None
        payload["kind"] = kind

        def apply(db):
            before = db.execute("SELECT * FROM connections WHERE id=?", (identifier,)).fetchone() if identifier else None
            if identifier and before is None:
                raise WorkbenchError(404, "connection_not_found", "没有找到该连接。")
            if before and values.get("config_version", before["config_version"]) != before["config_version"]:
                raise WorkbenchError(409, "connection_changed", "连接已由另一个入口更新。请重新读取。")
            connection_id = identifier or new_id("connection")
            revision = before["config_version"] + 1 if before else 1
            credential_ref = before["credential_ref"] if before and before["base_url"] == base and before["kind"] == kind else ""
            if secret:
                credential_ref = new_id("credential")
                folder = self.ws.root / "credentials"
                folder.mkdir(exist_ok=True)
                with os.fdopen(os.open(folder / credential_ref, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w",
                               encoding="utf-8") as output:
                    output.write(secret)
            default = bool(values.get("is_default", values.get("default",
                bool(before["is_default"]) if before and before["kind"] == kind else not db.execute(
                    "SELECT 1 FROM connections WHERE kind=? AND is_default=1", (kind,),
                ).fetchone())))
            if default:
                db.execute("UPDATE connections SET is_default=0 WHERE kind=?", (kind,))
            db.execute(
                """INSERT INTO connections (id,config_version,kind,name,base_url,model,protocol,credential_ref,
                    defaults,is_default,status,checked_at,capabilities,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,
                    'configured',NULL,'{}',?)
                   ON CONFLICT(id) DO UPDATE SET config_version=excluded.config_version,kind=excluded.kind,
                   name=excluded.name,base_url=excluded.base_url,model=excluded.model,protocol=excluded.protocol,
                   credential_ref=excluded.credential_ref,defaults=excluded.defaults,is_default=excluded.is_default,
                   status='configured',checked_at=NULL,capabilities='{}'""",
                (connection_id, revision, kind, name, base, model, protocol, credential_ref, serialize(defaults),
                 int(default), before["created_at"] if before else timestamp()),
            )
            frozen = {"id": connection_id, "config_version": revision, "kind": kind, "name": name, "base_url": base,
                      "model": model, "protocol": protocol, "credential_ref": credential_ref, "defaults": defaults}
            db.execute("INSERT INTO connection_versions VALUES (?,?,?)", (connection_id, revision, serialize(frozen)))
            return public(db.execute("SELECT * FROM connections WHERE id=?", (connection_id,)).fetchone())

        return self.ws.command("connections.save", key, payload, apply)

    def selected(self, kind, identifier=None, rev=None):
        with self.ws.transaction() as db:
            row = db.execute("SELECT * FROM connections WHERE " + ("id=?" if identifier else "kind=? AND is_default=1"),
                             (identifier or kind,)).fetchone()
            if not row:
                raise WorkbenchError(409, "connection_missing", "请先在设置中配置相应的模型连接。")
            version = rev if rev is not None else row["config_version"]
            saved = db.execute("SELECT config FROM connection_versions WHERE connection_id=? AND rev=?",
                               (row["id"], version)).fetchone()
            if not saved:
                raise WorkbenchError(409, "connection_version_missing", "原连接版本无法读取。")
            config = json.loads(saved[0])
            if config["kind"] != kind:
                raise WorkbenchError(409, "connection_kind_mismatch", "所选连接不能执行此类工序。")
            return config

    def secret(self, config):
        ref = config.get("credential_ref", "")
        if not ref:
            return ""
        if not re.fullmatch(r"credential_[a-f0-9]{32}", ref):
            raise WorkbenchError(409, "credential_missing", "连接凭据需要在本机重配。")
        try:
            path = self.ws.root / "credentials" / ref
            if not path.resolve().is_relative_to(self.ws.root):
                raise OSError()
            return path.read_text(encoding="utf-8")
        except OSError:
            raise WorkbenchError(409, "credential_missing", "连接凭据需要在本机重配。") from None

    def check(self, key, identifier):
        config = self.selected_for_any(identifier)
        revision = {"rev": config["config_version"]}
        with self.ws.transaction() as db:
            _, previous = self.ws.previous_command(db, f"{identifier}.check", key, revision)
        if previous is not None:
            return previous
        result = self.probe_config(config)

        def apply(db):
            before = db.execute("SELECT capabilities FROM connections WHERE id=? AND config_version=?",
                                (identifier, config["config_version"])).fetchone()
            previous = json.loads(before[0]) if before else {}
            db.execute("""
                INSERT INTO connection_checks(connection_id,connection_rev,checked_at,detail) VALUES (?,?,?,?)
                ON CONFLICT(connection_id,connection_rev) DO UPDATE SET checked_at=excluded.checked_at,detail=excluded.detail
                """, (identifier, config["config_version"], timestamp(), serialize(result)))
            db.execute(
                """UPDATE connections SET status=?,checked_at=?,capabilities=? WHERE id=? AND config_version=?""",
                ("verified" if previous.get("verified_methods") else result["state"], timestamp(),
                 serialize({**previous, **result}), identifier, config["config_version"]),
            )
            return {**result, "connection_rev": config["config_version"]}
        return self.ws.command(f"{identifier}.check", key, revision, apply)

    def probe(self, values):
        """Probe a draft. Never persist its credential, probe or resulting status."""
        config, identifier, secret = validate_config(values)
        if identifier:
            original = self.selected_for_any(identifier)
            if original["config_version"] != values.get("config_version"):
                raise WorkbenchError(409, "connection_changed", "连接已变化，请重新读取版本后测试草稿。")
            if not secret and original["base_url"] == config["base_url"] and original["kind"] == config["kind"]:
                config["credential_ref"] = original["credential_ref"]
        return self.probe_config(config, test_key=secret or None)

    def probe_config(self, config, *, test_key=None):
        kind, protocol = config["kind"], config["protocol"]
        result = {"protocol": protocol, "model": config["model"], "models": [],
                  "network": "untested", "auth": "untested", "model_status": "untested",
                  "unverified": {"chat": ["对话终止", "工具调用", "读图"],
                                 "image": ["生成", "参考编辑", "蒙版"],
                                 "video": ["生成", "参考帧", "原任务取回"],
                                 "cli": ["JSON 协议往返", "工具调用"]}[kind]}
        if kind == "cli":
            import shutil
            command = config["defaults"]["command"][0]
            exists = Path(command).is_file() or bool(shutil.which(command))
            result.update(probe="executable", state="configured" if exists else "missing_dependency",
                          note="检查专用 JSON 适配器可执行文件；未运行程序。")
        elif protocol == "minimax":
            result.update(probe="none", state="probe_unavailable",
                          note="此视频协议没有独立的无生成探针。既有任务请从制作记录查询。")
        else:
            result["probe"] = "GET /models"
            try:
                response = self.http(config, "GET", "/models", limit=4_000_000, timeout=8, test_key=test_key)
                listing = response.get("data") if isinstance(response, dict) else None
                if not isinstance(listing, list):
                    result.update(network="connected", state="probe_unavailable", note="此地址未返回可核对的模型目录。")
                else:
                    models = [item["id"] for item in listing if isinstance(item, dict) and isinstance(item.get("id"), str)]
                    present = config["model"] in models
                    result.update(state="connection_checked", network="connected", auth="accepted", models=models[:600],
                                  model_status="listed" if present else "not_listed",
                                  note="只读目录检查通过。" if present else "只读目录可访问，但没有列出选定模型。")
            except WorkbenchError as exc:
                status = exc.details.get("http_status")
                if status in (404, 405, 501):
                    result.update(state="probe_unavailable", network="connected", note="此服务不提供 /models 只读检查；制作能力待验。")
                elif status in (401, 403):
                    result.update(state="probe_failed", network="connected", auth="rejected", note="服务拒绝鉴权。请核对凭据。")
                else:
                    result.update(state="probe_failed", network="failed" if status is None else "connected",
                                  note="未能连到模型服务，请核对地址和网络。" if status is None else f"只读探针收到 HTTP {status}。")
                result.update(error_code=exc.code, http_status=status)
        return {**result, "status": result["state"], "message": result["note"]}

    def mark_verified(self, config, method):
        with self.ws.transaction(write=True) as db:
            before = db.execute("SELECT capabilities FROM connections WHERE id=? AND config_version=?",
                                (config["id"], config["config_version"])).fetchone()
            if not before:
                return
            detail = json.loads(before[0])
            methods = sorted(set(detail.get("verified_methods", [])) | {method})
            db.execute("UPDATE connections SET status='verified',capabilities=?,checked_at=? WHERE id=? AND config_version=?",
                       (serialize({**detail, "verified_methods": methods}), timestamp(), config["id"], config["config_version"]))

    def selected_for_any(self, identifier):
        with self.ws.transaction() as db:
            row = db.execute("SELECT kind FROM connections WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise WorkbenchError(404, "connection_not_found", "没有找到该连接。")
        return self.selected(row["kind"], identifier)

    def http(self, config, method, path, body=None, *, content_type="application/json", limit=48_000_000, on_event=None,
             timeout=180, test_key=None):
        secret = self.secret(config) if test_key is None else test_key
        data = (serialize(body).encode("utf-8") if not isinstance(body, bytes) else body) if body is not None else None
        req = Request(config["base_url"] + path, data=data, method=method,
                      headers={"Content-Type": content_type, "Accept": "text/event-stream, application/json"})
        if secret:
            req.add_unredirected_header("Authorization", "Bearer " + secret)
        try:
            with build_opener(NoRedirect()).open(req, timeout=timeout) as response:
                if "text/event-stream" in response.headers.get("Content-Type", ""):
                    return self._read_events(response, on_event, config["protocol"])
                payload = response.read(limit + 1)
                if len(payload) > limit:
                    raise WorkbenchError(502, "provider_response_too_large", "模型返回超出接收上限。")
                return json.loads(payload)
        except HTTPError as exc:
            # Do not copy provider bodies or headers into public logs.
            raise WorkbenchError(502, "provider_rejected", f"模型服务返回 HTTP {exc.code}。请检查连接及所选模型。",
                                 http_status=exc.code) from None
        except (URLError, TimeoutError, OSError, HTTPException):
            raise WorkbenchError(502, "provider_connection_lost", "模型连接中断，原请求保留待核对。") from None
        except (ValueError, RecursionError):
            raise WorkbenchError(502, "provider_invalid_response", "模型返回格式无法读取，未执行未完成的指令。") from None

    @staticmethod
    def _read_events(response, on_event, protocol="responses"):
        parser = read_chat_stream if protocol == "chat_completions" else read_responses_stream
        return parser(response, on_event)

    def import_legacy(self, key, root):
        root = Path(root).expanduser().resolve()
        try:
            settings = json.loads((root / "studio_settings.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            raise WorkbenchError(404, "legacy_settings_missing", "没有找到旧工作台的连接配置。") from None
        profile = {}
        database = root / "data" / "studio.sqlite3"
        if database.is_file():
            try:
                with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as db:
                    row = db.execute("SELECT detail FROM studio_production_profile WHERE singleton=1").fetchone()
                    if row:
                        profile = json.loads(row[0])
            except (sqlite3.Error, ValueError):
                pass
        # Read defaults without importing the legacy game host or executing its code.
        import ast
        if not profile:
            syntax = ast.parse((root / "production_profile.py").read_text(encoding="utf-8-sig"))
            profile = next(ast.literal_eval(node.value) for node in syntax.body if isinstance(node, ast.Assign)
                           and any(isinstance(t, ast.Name) and t.id == "PROFILE" for t in node.targets))
        secrets = {}
        for filename in ("openai.env", "minimax.env"):
            try:
                for line in (root / "data" / "config" / filename).read_text(encoding="utf-8-sig").splitlines():
                    name, equals, value = line.partition("=")
                    if equals and value.strip():
                        secrets[name.strip()] = value.strip()
            except OSError:
                pass
        result = []
        base = settings.get("openai_base_url") or settings.get("function_agent_base_url")
        if base:
            result.append(self.save(key + ":chat", {
                "kind": "chat", "name": "旧工作台对话", "base_url": base, "protocol": "responses",
                "model": profile["maker"]["model"], "api_key": secrets.get("OPENAI_API_KEY", ""),
                "defaults": {"reasoning_effort": profile["maker"].get("reasoning_effort")},
            }))
            result.append(self.save(key + ":image", {
                "kind": "image", "name": "旧工作台图像", "base_url": base, "protocol": "images",
                "model": profile["image"]["model"], "api_key": secrets.get("OPENAI_API_KEY", ""),
                "defaults": {"quality": profile["image"].get("quality", "medium")},
            }))
        if secrets.get("MINIMAX_API_KEY"):
            result.append(self.save(key + ":video", {
                "kind": "video", "name": "旧工作台视频", "base_url": "https://api.minimax.cn/v2", "protocol": "minimax",
                "model": profile["video"]["model"], "api_key": secrets["MINIMAX_API_KEY"], "defaults": profile["video"],
            }))
        return {"connections": result}
