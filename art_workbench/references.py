"""Stable, project-scoped input identities. A recipe port is not a reference purpose."""
from __future__ import annotations

import json
import math

from .errors import WorkbenchError

PURPOSES = {
    "identity": "身份", "style": "风格", "pose": "姿势", "composition": "构图",
    "structure": "结构", "material": "材质", "rhythm": "节奏", "base": "修改起点",
    "mask": "蒙版", "preserve": "保留项", "reference": "参考",
}
ALIASES = {**{label: key for key, label in PURPOSES.items()},
           "母版": "identity", "保持": "preserve", "保持范围": "preserve", "底稿": "base", "source": "base",
           "条件参考": "reference"}
RANGE_KEYS = {"region", "frames", "time", "priority"}


def purpose_of(value, *, legacy=False):
    if isinstance(value, str):
        canonical = ALIASES.get(value, value)
        if canonical in PURPOSES:
            return canonical
    if legacy:
        return "legacy_unknown"
    raise WorkbenchError(422, "invalid_reference_purpose", "请选择确切的参考用途。")


def reference_label(ref):
    purpose = purpose_of(ref.get("purpose", ref.get("role")), legacy=True)
    label = PURPOSES.get(purpose, "旧记录 · 未识别用途")
    range_parts = [f"{key}={json.dumps(ref[key], ensure_ascii=False, sort_keys=True)}"
                   for key in ("region", "frames", "time", "priority") if key in ref]
    return "参考用途：" + label + ("；" + "；".join(range_parts) if range_parts else "")


def reference_shape(ref, *, recipe=False):
    if not isinstance(ref, dict) or not isinstance(ref.get("version_id"), str):
        raise WorkbenchError(422, "invalid_reference", "引用需要明确的作品版本及用途。")
    allowed = {"version_id", "purpose", "asset_id", "sha256", *RANGE_KEYS}
    if recipe:
        allowed.add("role")
    if set(ref) - allowed:
        raise WorkbenchError(422, "invalid_reference", "引用包含不支持的字段。")
    if recipe and "role" not in ref and "purpose" not in ref:
        raise WorkbenchError(422, "invalid_reference_purpose", "请指定引用用途或配方输入端。")
    result = {key: ref[key] for key in ("version_id", "asset_id", "sha256") if key in ref}
    if "purpose" in ref or not recipe:
        result["purpose"] = ("legacy_unknown" if recipe and ref.get("purpose") == "legacy_unknown"
                             and isinstance(ref.get("role"), str) and purpose_of(ref["role"], legacy=True) == "legacy_unknown"
                             else purpose_of(ref.get("purpose")))
    if recipe:
        semantic = result.get("purpose", "reference")
        role = ref.get("role", "source" if semantic == "base" else semantic)
        if not isinstance(role, str) or not role.strip() or len(role) > 80:
            raise WorkbenchError(422, "invalid_reference_role", "配方输入端名称无效。")
        result["role"] = role
        # Existing recipes name ports (image, last_frame, component, …). Keep
        # those ports even when they have no semantic equivalent.
        if "purpose" not in result:
            result["purpose"] = purpose_of(role, legacy=True)
    if "region" in ref:
        rect = ref["region"]
        if (not isinstance(rect, dict) or set(rect) != {"x", "y", "width", "height"}
                or any(type(v) is not int for v in rect.values())
                or min(rect["x"], rect["y"]) < 0 or min(rect["width"], rect["height"]) < 1):
            raise WorkbenchError(422, "invalid_reference_region", "参考选区需要有效的原图像素坐标。")
        result["region"] = rect
    for key in ("frames", "time"):
        if key not in ref:
            continue
        interval = ref[key]
        if not isinstance(interval, dict) or set(interval) != {"start", "end"}:
            raise WorkbenchError(422, "invalid_reference_interval", "参考区间需要起点和终点。")
        start, end = interval["start"], interval["end"]
        if key == "frames":
            valid = all(type(v) is int and 1 <= v <= 1_000_000 for v in (start, end)) and start <= end
        else:
            valid = all(type(v) in (int, float) and 0 <= v <= 1_000_000 for v in (start, end)) and start < end
        if not valid:
            raise WorkbenchError(422, "invalid_reference_interval", "参考区间无效；帧从 1 开始，时间用秒。")
        result[key] = interval
    if "frames" in result and "time" in result:
        raise WorkbenchError(422, "invalid_reference_interval", "请使用帧段或时间，不能同时指定两套区间。")
    if "priority" in ref:
        value = ref["priority"]
        if type(value) is not int or not 0 <= value <= 100:
            raise WorkbenchError(422, "invalid_reference_priority", "参考优先级需要 0 到 100 的整数。")
        result["priority"] = value
    return result


def freeze_reference(db, project, ref):
    from .service import version_for
    version = version_for(db, ref["version_id"], project)
    for key, actual in (("asset_id", version["asset_id"]), ("sha256", version["blob"])):
        if key in ref and ref[key] != actual:
            raise WorkbenchError(409, "reference_changed", "引用的作品、版本和文件指纹不一致。")
    if rect := ref.get("region"):
        if rect["x"] + rect["width"] > version["width"] or rect["y"] + rect["height"] > version["height"]:
            raise WorkbenchError(422, "invalid_reference_region", "参考选区超出原图画布。")
    if "frames" in ref or "time" in ref:
        row = db.execute("SELECT detail FROM version_metadata WHERE version_id=?", (version["id"],)).fetchone()
        detail = json.loads(row["detail"]) if row else {}
        if "frames" in ref:
            frames = detail.get("frames")
            if not isinstance(frames, list) or ref["frames"]["end"] > len(frames):
                raise WorkbenchError(422, "invalid_reference_interval", "帧段超出此版本的已知帧。")
        else:
            frames = detail.get("frames", [])
            duration_ms = sum(f.get("duration_ms", 0) for f in frames if isinstance(f, dict)) if isinstance(frames, list) else 0
            seconds = detail.get("duration_seconds", duration_ms / 1000)
            if type(seconds) not in (int, float) or not math.isfinite(seconds) or ref["time"]["end"] > seconds:
                raise WorkbenchError(422, "invalid_reference_interval", "时间段超出此版本的已知时长。")
    return {**ref, "asset_id": version["asset_id"], "sha256": version["blob"]}
