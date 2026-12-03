"""Human artifact identities, separate from instructions, methods and versions."""
from __future__ import annotations

import re

from .errors import WorkbenchError

METHOD_NAMES = {
    "provider.generate@1": "生成图像", "provider.edit@1": "修改图像", "provider.video@1": "制作视频",
    "local.crop@1": "裁切画面", "local.resize@1": "调整尺寸", "local.canvas@1": "适配画布",
    "local.adjust@1": "调整颜色", "local.refine@1": "局部修改",
    "sequence.edit@1": "整理动作时序", "sequence.sheet@1": "整理精灵表",
    "character.clips@1": "整理角色动作", "rig.cutout_bake@1": "制作分件动画",
    "background.parallax@1": "制作分层背景", "terrain.map@1": "制作地图",
    "terrain.autotile@1": "铺设地形", "ui.nine_slice@1": "制作界面状态",
    "vfx.procedural@1": "制作特效", "vfx.effekseer@1": "制作特效",
    "export.godot@1": "导出 Godot 资源", "video.extract@1": "提取视频帧",
}


def title_value(value):
    if value is None:
        return None
    if (not isinstance(value, str) or not value.strip() or len(value.strip()) > 60
            or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise WorkbenchError(422, "invalid_artifact_title", "作品名称请使用 1–60 字的单行短名称；制作要求另行填写。")
    return value.strip()


def method_name(method):
    return METHOD_NAMES.get(method, "加工素材")


def artifact_title(method, params, *, base_name=None, explicit=None):
    if explicit:
        return title_value(explicit)
    if base_name:
        return base_name
    if isinstance(params.get("name"), str) and 0 < len(params["name"].strip()) <= 60 and "\n" not in params["name"]:
        return params["name"].strip()
    identity = params.get("identity")
    prompt = str(params.get("prompt", ""))
    if not isinstance(identity, str) or not identity.strip():
        # This is only a legacy/default display-name fallback, never an
        # interpretation of permission or a production instruction.
        named = re.search(r'(?:角色|名为|名字|叫作|人物)[^“「"。\n]{0,14}[“「"]([^”」"\n]{1,20})[”」"]', prompt)
        identity = named[1] if named else ""
    identity = identity.strip()[:24]
    category = ("角色设定" if "角色" in prompt else "场景图" if "场景" in prompt and "无场景" not in prompt
                else "图像") if method in ("provider.generate@1", "provider.edit@1") else {
        "provider.video@1": "视频片段", "character.clips@1": "角色动作", "sequence.sheet@1": "精灵表",
        "sequence.edit@1": "动作序列", "background.parallax@1": "分层背景", "terrain.map@1": "地图",
        "ui.nine_slice@1": "界面状态", "vfx.procedural@1": "特效", "vfx.effekseer@1": "特效",
    }.get(method, "素材")
    return identity + " · " + category if identity else category


def repair_generated_names(workspace):
    """Repair only the old exact prompt-derived default, never a user's rename."""
    from .workspace import event
    changed = []
    with workspace.transaction(write=True) as db:
        rows = db.execute("""SELECT a.id,a.name,a.project_id,w.method,w.params,w.context_snapshot
            FROM assets a JOIN versions v ON v.asset_id=a.id JOIN work_orders w ON w.id=v.work_id
            LEFT JOIN asset_metadata m ON m.asset_id=a.id
            WHERE v.parent_id IS NULL AND COALESCE(m.rev,0)=0""").fetchall()
        import json
        for row in rows:
            params = json.loads(row["params"])
            prompt = params.get("prompt")
            if not isinstance(prompt, str) or row["name"] != prompt[:100]:
                continue
            display = json.loads(row["context_snapshot"]).get("display", {})
            name = artifact_title(row["method"], params, explicit=display.get("title"))
            if name == row["name"]:
                continue
            if not db.execute("UPDATE assets SET name=? WHERE id=? AND name=?", (name, row["id"], row["name"])).rowcount:
                continue
            event(db, row["project_id"], "asset.name_repaired", row["id"],
                  previous_name=row["name"], name=name, reason="prompt_used_as_automatic_name")
            changed.append(row["id"])
    return changed
