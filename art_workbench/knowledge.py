"""Versioned production guidance, shipped with the actual executable methods."""
from __future__ import annotations

import json

from .errors import WorkbenchError
from .workspace import serialize, timestamp


def project_reviews(db, project):
    if project is None:
        return {}
    published = {}
    for row in db.execute(
        "SELECT id,rev,detail FROM method_publications WHERE project_id=? AND verified=1 ORDER BY rev",
        (project,),
    ):
        published[row["id"]] = {"revision": row["rev"], **json.loads(row["detail"])}
    return published


EXPERIENCE = {
    "local.masked_composite@1": {
        "sources": [{"title": "Pillow compositing", "url": "https://pillow.readthedocs.io/en/stable/reference/Image.html#PIL.Image.composite"}],
        "steps": ["固定源、编辑结果和可写灰度蒙版；三份画布必须等大。", "黑色区保持，白色区可写，灰色区混合。", "生成候选后检查完整 RGBA 保持区和接缝。"],
        "checks": ["蒙版外逐像素 RGBA 相同，包括透明像素下的颜色。", "检查选区接缝和实际游戏背景。"],
        "limits": ["不能把生成器改变尺寸的结果直接作为硬保留合成。", "不从图片相似度推断硬保留。"],
        "examples": [{"label": "透明底下RGB", "kind": "negative", "expectation": "只比较可见RGB会漏掉透明通道与隐藏RGB改变；用全RGBA验证。"},
                     {"label": "保留区测试", "kind": "verified_fixture", "expectation": "test_pipeline_media检查黑色区全RGBA恒等。"}],
    },
    "sequence.edit@1": {
        "sources": [{"title": "Aseprite animation tags", "url": "https://www.aseprite.org/docs/tags/"}],
        "steps": ["按明确的动作和方向提供同尺寸源帧。", "设置逐帧时长、循环方式、锚点和事件。", "只改指定区间，原片/其它动作保持引用。"],
        "checks": ["逐帧字节与时长映射。", "循环首尾、关键击中与着地事件。"],
        "limits": ["改速和选帧不会补出缺失动作或消除身份漂移。"],
        "examples": [{"label": "非等时长选帧", "kind": "verified_fixture", "expectation": "原帧80/120/160ms按总时长重分，事件跟随原帧映射。"}],
    },
    "vfx.effekseer@1": {
        "sources": [{"title": "Effekseer recording", "url": "https://effekseer.github.io/Help_Tool/en/ToolReference/record.html"}],
        "steps": ["选择实际安装的固定预设和依赖。", "按起势、峰值、消散分阶段设置。", "保留配方与图集，在深浅背景和引擎检查混合。"],
        "checks": ["阶段完整且不过界，事件时序可读。", "普通透明与加色的材质分别消费。"],
        "limits": ["固定配方组合不能宣称任意画风或完整粒子编辑器。"],
        "examples": [{"label": "保持飞行只改峰值", "kind": "verified_fixture", "expectation": "返工只重渲染修改阶段，原flight帧指纹相同。"}],
    },
    "terrain.autotile@1": {
        "sources": [{"title": "Tiled terrain sets", "url": "https://doc.mapeditor.org/en/stable/manual/terrain/"}],
        "steps": ["固定网格、地表与邻边规则。", "用实际邻居掩码选择地块。", "导出地图与碰撞，在相机路径内看拼接。"],
        "checks": ["已声明邻边规则覆盖，不使用缺规则的随机边角。", "碰撞与遮挡单独检查。"],
        "limits": ["当前四边邻接不等价于任意角地形或所有wang组合。"],
        "examples": [{"label": "缺邻边规则", "kind": "negative", "expectation": "缺失组合拒绝而非换相近tile；保留可修的规则说明。"}],
    },
    "ui.nine_slice@1": {
        "sources": [{"title": "Godot StyleBoxTexture", "url": "https://docs.godotengine.org/en/stable/classes/class_styleboxtexture.html"}],
        "steps": ["给出真实常态、聚焦、按下和禁用图。", "设置图像边距、内容边距及目标尺寸。", "检查多尺寸边角、长中文与焦点。"],
        "checks": ["四角保持，内容区非负。", "动态文字和输入焦点在消费端可读。"],
        "limits": ["九宫格图像通过不代表游戏交互或对比度已通过。"],
        "examples": [{"label": "过小目标尺寸", "kind": "negative", "expectation": "尺寸不足容纳边距时拒绝。"}],
    },
}


def guide(method):
    from .pipeline_catalog import DESCRIPTIONS
    experience = EXPERIENCE.get(method["id"], {
        "sources": [],
        "steps": [method.get("description", DESCRIPTIONS.get(method["id"], "按方法契约准备输入。")),
                  "固定原件、参数和用途后执行，再审阅本次候选。"],
        "checks": ["检查实际类型、尺寸、来源和交付用途。", "生成器与确定性加工的验证分别记录。"],
        "limits": ["可用范围以当前方法与真实样本为准；未测条件保持待验。"],
        "examples": [],
    })
    return {"version": method["id"], "status": "published" if method.get("status") == "available" else "experimental",
            **experience, "examples": list(experience["examples"])}


def save_note(service, key, work_id, text):
    from .service import text_value
    text = text_value(text, "制作复盘", 12000)
    def apply(db):
        work = db.execute("SELECT * FROM work_orders WHERE id=?", (work_id,)).fetchone()
        if not work:
            raise WorkbenchError(404, "work_not_found", "没有找到这份制作。")
        output = db.execute("SELECT id,blob FROM versions WHERE work_id=?", (work_id,)).fetchone()
        revision = db.execute("SELECT COALESCE(MAX(rev),0)+1 FROM method_publications WHERE id=?", (work["method"],)).fetchone()[0]
        detail = {"project_id": work["project_id"], "work_id": work_id, "notes": text, "params": json.loads(work["params"]),
                  "result_version_id": output["id"] if output else None, "result_sha256": output["blob"] if output else None,
                  "work_state": work["state"]}
        db.execute("""INSERT INTO method_publications(id,rev,detail,verified,created_at,project_id)
                      VALUES (?,?,?,0,?,?)""",
                   (work["method"], revision, serialize(detail), timestamp(), work["project_id"]))
        return {"method": work["method"], "rev": revision, "verified": False, **detail}
    return service.workspace.command(f"{work_id}.note", key, {"text": text}, apply)


def notes(service, work_id):
    with service.workspace.transaction() as db:
        rows = db.execute(
            """SELECT m.* FROM method_publications m JOIN work_orders w
               ON w.project_id=m.project_id AND w.method=m.id
               WHERE w.id=? AND json_extract(m.detail,'$.work_id')=w.id ORDER BY m.rev DESC""", (work_id,),
        )
        return {"notes": [{"method": row["id"], "rev": row["rev"], "verified": bool(row["verified"]), **json.loads(row["detail"])}
                          for row in rows]}


def publish_note(service, key, work_id, rev):
    if type(rev) is not int or rev < 1:
        raise WorkbenchError(422, "note_revision_invalid", "请选择已保存的复盘版本。")
    def apply(db):
        row = db.execute(
            """SELECT m.* FROM method_publications m JOIN work_orders w
               ON w.project_id=m.project_id AND w.method=m.id
               WHERE w.id=? AND json_extract(m.detail,'$.work_id')=w.id AND m.rev=?""",
            (work_id, rev),
        ).fetchone()
        if not row:
            raise WorkbenchError(404, "note_missing", "没有找到这份复盘草稿。")
        detail = json.loads(row["detail"])
        if not detail["result_version_id"]:
            raise WorkbenchError(409, "note_needs_evidence", "此记录缺少可审阅的实际产物，保留为反例草稿。")
        db.execute("UPDATE method_publications SET verified=1 WHERE id=? AND rev=?", (row["id"], rev))
        search_key = serialize([row["project_id"], "note:" + row["id"], str(rev)])
        db.execute("DELETE FROM knowledge_search WHERE key=?", (search_key,))
        db.execute("INSERT INTO knowledge_search(key,project_scope,text) VALUES(?,?,?)",
                   (search_key, row["project_id"], detail["notes"] + " " + row["id"]))
        return {"method": row["id"], "rev": rev, "verified": True}
    return service.workspace.command(f"{work_id}.note.publish", key, {"rev": rev}, apply)
