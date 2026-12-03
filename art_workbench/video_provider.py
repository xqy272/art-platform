"""Original MiniMax job identity is reused across query/download/processing."""
import base64
import json
import time
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener

from .connections import NoRedirect
from .errors import WorkbenchError
from .workspace import serialize, timestamp


def run_video(production, row, params, inputs):
    ws = production.ws
    config = production.connections.selected("video", row["connection_id"], row["connection_rev"])
    if config["protocol"] != "minimax":
        raise WorkbenchError(422, "video_protocol_unavailable", "此视频协议尚未接入。")
    with ws.transaction() as db:
        request = db.execute("SELECT * FROM external_requests WHERE work_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1",
                             (row["id"],)).fetchone()
    if not request:
        raise WorkbenchError(409, "approval_missing", "此视频生成尚未批准。")
    if request["request_hash"] != production.proposal(row):
        raise WorkbenchError(409, "approval_changed", "当前视频参数已改变，请重新核对提案。")
    receipt = json.loads(request["receipt"])
    if receipt.get("video_blob"):
        raw = ws.read_blob(receipt["video_blob"])
        return decode(raw, params, config, request["provider_id"])
    provider_id = request["provider_id"]
    if not provider_id:
        if request["state"] != "prepared":
            raise WorkbenchError(409, "acceptance_unknown", "视频受理尚待核对，未重发请求。")
        production.require_provider_space(row["method"])
        content = [{"type": "text", "text": params["prompt"]}]
        for role, name in (("first_frame", "source"), ("last_frame", "last_frame")):
            if name in inputs:
                content.append({"type": "image_url", "image_url": {
                    "url": "data:image/png;base64," + base64.b64encode(inputs[name]).decode()}, "role": role})
        defaults = config["defaults"]
        body = {"model": config["model"], "content": content,
                "resolution": str(params.get("resolution", defaults.get("resolution", "480p"))).upper(),
                "duration": params.get("duration_seconds", defaults.get("duration_seconds", 5))}
        if "source" not in inputs:
            body["ratio"] = params.get("aspect_ratio", defaults.get("aspect_ratio", "16:9"))
        with ws.transaction(write=True) as db:
            active = db.execute("SELECT 1 FROM work_orders WHERE id=? AND state='running' AND epoch=? AND attempt=?",
                                (row["id"], row["epoch"], row["attempt"])).fetchone()
            if not active:
                raise WorkbenchError(409, "work_stopped", "此视频工作已停止，未派发。")
            db.execute("UPDATE external_requests SET state='submitting',updated_at=? WHERE id=?", (timestamp(), request["id"]))
        try:
            response = production.connections.http(config, "POST", "/video_generation", body)
            provider_id = str(response.get("task_id") or "")
            if not provider_id:
                raise WorkbenchError(502, "video_identity_missing", "视频服务没有返回任务身份，未重新提交。")
        except WorkbenchError as exc:
            rejected = exc.code == "provider_rejected" and exc.details.get("http_status", 500) < 500
            with ws.transaction(write=True) as db:
                db.execute("UPDATE external_requests SET state=?,updated_at=? WHERE id=?",
                           ("rejected" if rejected else "acceptance_unknown", timestamp(), request["id"]))
                if rejected:
                    db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-1) WHERE project_id=?", (row["project_id"],))
            raise
        with ws.transaction(write=True) as db:
            db.execute("UPDATE external_requests SET state='submitted',provider_id=?,updated_at=? WHERE id=?",
                       (provider_id, timestamp(), request["id"]))
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        try:
            response = production.connections.http(config, "GET", "/query/video_generation/" + quote(provider_id, safe=""))
        except WorkbenchError:
            break
        task = response.get("task") or response
        state = str(task.get("status", "")).lower()
        if state in ("failed", "cancelled", "fail"):
            with ws.transaction(write=True) as db:
                db.execute("UPDATE external_requests SET state='rejected',receipt=?,updated_at=? WHERE id=?",
                           (serialize({"provider_state": state}), timestamp(), request["id"]))
                db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-1) WHERE project_id=?", (row["project_id"],))
            raise WorkbenchError(502, "video_generation_failed", "原视频任务失败，身份和回执已保留。")
        if state in ("succeeded", "success", "completed"):
            url = (task.get("content") or {}).get("url") or task.get("download_url")
            if not isinstance(url, str) or urlsplit(url).scheme != "https":
                raise WorkbenchError(502, "video_download_missing", "原视频任务已完成，缺下载地址；可查询原任务续取。")
            try:
                with build_opener(NoRedirect()).open(Request(url), timeout=90) as remote:
                    raw = remote.read(96 * 1024 * 1024 + 1)
                    expected = remote.headers.get("Content-Length")
                if expected and len(raw) != int(expected) or len(raw) > 96 * 1024 * 1024:
                    raise ValueError()
            except (OSError, ValueError):
                raise WorkbenchError(502, "video_download_incomplete", "原片未完整下载，可继续原任务获取。") from None
            with ws.media_guard:
                digest = ws.put_blob(raw)
                with ws.transaction(write=True) as db:
                    db.execute("UPDATE external_requests SET state='completed',receipt=?,updated_at=? WHERE id=?",
                               (serialize({"video_blob": digest, "provider_state": state}), timestamp(), request["id"]))
                    db.execute("UPDATE project_limits SET reserved=MAX(0,reserved-1),settled=settled+1 WHERE project_id=?",
                               (row["project_id"],))
            result = decode(raw, params, config, provider_id)
            production.connections.mark_verified(config, "video_generation")
            return result
        with ws.transaction() as db:
            active = db.execute("SELECT state FROM work_orders WHERE id=?", (row["id"],)).fetchone()
        if not active or active["state"] != "running":
            raise WorkbenchError(409, "video_job_still_remote", "平台已停止后续步骤。原视频任务保留，未声称撤销。")
        time.sleep(3)
    raise WorkbenchError(409, "video_job_pending", "视频仍在远端处理。可查询原任务继续，不会再次生成。")


def decode(raw, params, config, provider_id):
    from .pipeline_media import execute
    result = execute("video.extract@1", {"source": raw}, {
        "fps": params.get("fps", 8), "duration_ms": params.get("clip_duration_ms", 2000),
    })
    return result.files, {**result.metadata, "connection_id": config["id"],
                          "connection_rev": config["config_version"], "provider_id": provider_id,
                          "method": "provider.video@1", "artistic_review": "pending"}
