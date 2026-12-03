"""Immutable stage guidance, indexed within its explicit publishing scope."""
from __future__ import annotations

import json
import re

from .errors import WorkbenchError
from .knowledge import EXPERIENCE
from .workspace import event, new_id, serialize, sha, timestamp

PHASES = ("prepare", "execute", "review", "revise")
EVIDENCE = ("discovered", "documented", "locally_verified", "production_verified")
TAGS = {
    "local.crop@1": ["裁切", "构图", "提灯", "尺寸", "v2"],
    "local.masked_composite@1": ["精修", "硬保留", "蒙版", "遮罩", "光", "发光"],
    "sequence.edit@1": ["动作", "行走", "走路", "时序", "帧", "v2"],
    "vfx.effekseer@1": ["特效", "发光", "阶段", "混合", "光"],
    "terrain.autotile@1": ["地形", "地块", "边角", "地图"],
    "ui.nine_slice@1": ["九宫格", "聚焦", "状态", "长文本", "UI"],
    "local.refine@1": ["帧段", "背向", "动作", "保留", "精修", "定点", "local.refine@1"],
    "character.clips@1": ["角色", "母版", "方向", "八向", "动作", "非对称"],
    "local.pixelize@1": ["原生像素", "色板", "网格", "量化", "最近邻"],
    "background.parallax@1": ["背景", "视差", "场景", "镜头", "分层"],
    "export.godot@1": ["完整项目", "Godot", "引擎", "交付", "事件", "碰撞"],
}

EXTENDED_GUIDES = {
    "character.clips@1": {
        "steps": ["固定母版、画幅、支点、动作与方向矩阵；每帧输入指向同项目真实版本。",
                  "逐槽给出 frames、durations_ms、anchor 和 events；不对称外观须提供实际方向，不能依赖镜像补齐。",
                  "保存角色组及独立槽位；固定反馈用 local.refine@1 的 clip_id、从1计的含末帧范围。"],
        "checks": ["检查全部要求的动作方向组合、逐帧时长、落脚支点和实际事件；在游戏尺寸看身份与剪影。",
                   "返工后逐文件比较其它槽位；分别登记技术结果、独立人审与采用。"],
        "limits": ["组织已有帧不等于自动生成动作；不会自动补帧、软体变形或消除漂移。"], "sources": [],
    },
    "local.pixelize@1": {
        "steps": ["区分原生逐像素源与待量化图片；固定目标画幅、透明阈值和明确RGB色板。",
                  "确定性量化只使用给定色板和最近邻采样；保留原件与配方。"],
        "checks": ["检查每个不透明像素属于色板、透明边界与网格；按整数倍率看轮廓，原尺寸看可读性。",
                   "局部改稿保持其它动作和未选区域；在 Godot 使用最近邻与整数缩放。"],
        "limits": ["量化不会创作合理的像素轮廓；原生像素艺术与调色技术分别验收。"], "sources": [],
    },
    "background.parallax@1": {
        "steps": ["固定远中近图层、原始分辨率、透明/遮挡关系及完整镜头起止。",
                  "按各层 factor_x/factor_y、位置和重复方式组装；先检查端点露底，再在引擎移动镜头。"],
        "checks": ["分别核对两端覆盖、接缝、遮挡和滚动速度；原尺寸检查角色与场景可读性。",
                   "只改指定 layer_id 时，其它层的源字节与运动参数必须保持。"],
        "limits": ["平移合成不会补画遮挡区域；仅有首屏预览不能证明整个镜头路径已通过。"], "sources": [],
    },
    "export.godot@1": {
        "steps": ["从明确选定版本读取媒体清单与文件哈希，按角色、地形、特效、背景和UI登记交付槽位。",
                  "各槽位导出对应 Godot 资源；成套工程用固定组合配方引用所选资源，并保存版本表与ZIP指纹。",
                  "用固定 Godot 运行而非仅检查文本；版本采用与固定交付分别登记，移交后核对原包字节。"],
        "checks": ["实际加载动作和事件、TileMap碰撞、分层混合、视差及UI焦点；测试至少一个可操作场景。",
                   "换目录导入项目和整库恢复后，固定包哈希相同、未结工作不自动派发。"],
        "limits": ["单资产导出不自动生成游戏玩法；完整试玩配方见 production_demos.py，艺术可用性需独立人审。"], "sources": [],
    },
}


def shipped():
    from .method_examples import list_examples
    examples = list_examples()
    crop = {"steps": ["固定修改起点；用原图像素指定左、上、宽和高。", "在画布边界内用 local.crop@1 裁切；不改变原件。"],
            "checks": ["解码候选，核对宽高。", "核对输入哈希及候选来源；需人审构图。"],
            "limits": ["裁切不补画、不保持原画布；有保护项或范围冲突先澄清。"], "sources": []}
    result = []
    refine = {"steps": ["固定角色组或槽位的基底版本，读取实际动作、方向和帧数。",
                        "local.refine@1 的帧从 1 开始、含末帧；使用可核对的调整配方。"],
              "checks": ["比较逐帧哈希，核对未选帧、其它槽位与原采用保留。", "技术合格后按真实游戏尺寸人审。"],
              "limits": ["调色不是重画姿态。不能从改变角色组来推断其它动作已修改。"], "sources": []}
    for method, guidance in {**EXPERIENCE, "local.crop@1": crop, "local.refine@1": refine, **EXTENDED_GUIDES}.items():
        cases = [sample for sample in examples if sample["method"] == method]
        result.append({
            "schema_version": 1, "id": method.split("@")[0] + ".stages", "version": "1.0.0", "method": method,
            "title": guidance["steps"][0], "summary": "；".join(guidance["limits"]),
            "tags": TAGS[method], "applies": {"stages": list(PHASES), "excludes": guidance["limits"]},
            "inputs": {"contract": method}, "outputs": {"candidate": True, "adopted": False},
            "requires": {"executor": method, "network": False, "license": "repository code; external tools retain their licenses"},
            "phases": {"prepare": guidance["steps"][:1], "execute": guidance["steps"][1:] or guidance["steps"],
                       "review": guidance["checks"], "revise": [*guidance["limits"], "固定失败版本、范围与保留项；重新产生候选。"]},
            "examples": cases, "sources": guidance["sources"],
            "validation": [{"kind": "local_fixture", "test": "test_pipeline_media", "scope": "technical fixtures only"}],
            "evidence": "locally_verified", "rights": "repository-authored guidance and synthetic practice fixtures",
        })
        if method in EXTENDED_GUIDES:
            from .pipeline_catalog import schema_for
            result[-1]["inputs"] = {"contract": method, "params_schema": schema_for(method),
                                     "file_limits": {"count": 4096, "bytes": 256 * 1024 * 1024}}
            result[-1]["validation"] = [{"kind": "local_fixture", "test": "test_project_acceptance",
                                          "scope": "Native Godot plus deterministic original production demos; artistic review pending"}]
    return result


class MethodPacks:
    def __init__(self, service):
        self.service, self.ws = service, service.workspace

    def ensure(self):
        with self.ws.transaction() as db:
            present = {row[0] for row in db.execute("SELECT id FROM method_packages WHERE project_scope='' AND version='1.0.0'")}
            if {method.split("@")[0] + ".stages" for method in TAGS} <= present:
                return
        with self.ws.media_guard:
            packages = [(p, self.ws.put_blob(serialize(p).encode())) for p in shipped()]
            with self.ws.transaction(write=True) as db:
                for package, digest in packages:
                    if db.execute("""SELECT 1 FROM method_packages WHERE project_scope='' AND id=? AND version=?""",
                                  (package["id"], package["version"])).fetchone():
                        continue
                    db.execute("INSERT INTO method_packages VALUES(?,?,'',?,?,'active',?,?)",
                               (package["id"], package["version"], package["method"], digest, package["evidence"], timestamp()))
                    db.execute("INSERT OR IGNORE INTO method_defaults VALUES('',?,?,?,1)",
                               (package["method"], package["id"], package["version"]))
                    self.index(db, "", package, digest)

    @staticmethod
    def index(db, project, package, digest):
        key = serialize([project, package["id"], package["version"]])
        db.execute("DELETE FROM knowledge_search WHERE key=?", (key,))
        db.execute("INSERT INTO knowledge_search(key,project_scope,text) VALUES(?,?,?)",
                   (key, project, " ".join([package["title"], package["summary"], package["version"], *package["tags"]])))

    def get(self, project, identifier, version, phase=None):
        from .service import project_for
        self.ensure()
        if phase is not None and phase not in PHASES:
            raise WorkbenchError(422, "invalid_method_phase", "请选择准备、执行、检查或返工阶段。")
        with self.ws.transaction() as db:
            if project:
                project_for(db, project)
            row = db.execute("""SELECT * FROM method_packages WHERE id=? AND version=? AND project_scope IN ('',?)
                               ORDER BY project_scope DESC LIMIT 1""", (identifier, version, project or "")).fetchone()
        if not row:
            raise WorkbenchError(404, "method_package_missing", "没有找到当前范围可用的此方法版本。")
        package = json.loads(self.ws.read_blob(row["blob"]))
        if phase:
            package = {**{k: v for k, v in package.items() if k not in ("phases", "examples")},
                       "phase": phase, "guide": package["phases"][phase],
                       "examples": package["examples"][:3]}
        return {**package, "sha256": row["blob"], "lifecycle": row["lifecycle"], "project_scope": row["project_scope"]}

    def selected(self, project, method):
        self.ensure()
        with self.ws.transaction() as db:
            row = db.execute("""SELECT p.* FROM method_defaults d JOIN method_packages p
                ON p.project_scope IN ('',d.project_scope) AND p.id=d.pack_id AND p.version=d.pack_version
                WHERE d.project_scope IN ('',?) AND d.method=? ORDER BY d.project_scope DESC,p.project_scope DESC LIMIT 1""",
                (project or "", method)).fetchone()
        if not row or row["lifecycle"] != "active":
            return None
        return {"pack_id": row["id"], "version": row["version"], "blob": row["blob"], "sha256": row["blob"],
                "evidence": row["evidence"], "project_scope": row["project_scope"]}

    def search(self, project, query="", *, phase=None, method=None, limit=5):
        from .service import project_for
        self.ensure()
        query = str(query).strip()[:120]
        if phase is not None and phase not in PHASES:
            raise WorkbenchError(422, "invalid_method_phase", "阶段无效。")
        with self.ws.transaction() as db:
            if project:
                project_for(db, project)
            if query:
                if len(query) >= 3:
                    rows = db.execute("""SELECT key FROM knowledge_search WHERE project_scope IN ('',?)
                        AND knowledge_search MATCH ? ORDER BY rank LIMIT 100""",
                        (project or "", 'text : "' + query.replace('"', '""') + '"')).fetchall()
                else:
                    term = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
                    rows = db.execute("""SELECT key FROM knowledge_search WHERE project_scope IN ('',?)
                                          AND text LIKE ? ESCAPE '\\' LIMIT 100""", (project or "", term)).fetchall()
                keys = [json.loads(r["key"]) for r in rows]
            else:
                keys = [(r["project_scope"], r["id"], r["version"]) for r in db.execute(
                    "SELECT * FROM method_packages WHERE project_scope IN ('',?) ORDER BY id,version", (project or "",))]
            found = []
            cases = []
            for scope, identifier, version in keys:
                if identifier.startswith("note:"):
                    note = db.execute("""SELECT * FROM method_publications WHERE project_id=? AND id=? AND rev=? AND verified=1""",
                                      (scope, identifier[5:], int(version))).fetchone()
                    if note:
                        detail = json.loads(note["detail"])
                        cases.append({"id": identifier, "version": version, "method": note["id"], "project_scope": scope,
                                      "kind": "project_case", "summary": detail["notes"][:1200],
                                      "work_id": detail["work_id"], "result_version_id": detail["result_version_id"],
                                      "evidence": "single-reviewed-work"})
                    continue
                row = db.execute("SELECT * FROM method_packages WHERE project_scope=? AND id=? AND version=?",
                                 (scope, identifier, version)).fetchone()
                if row is None or row["lifecycle"] != "active" or (method and row["method"] != method):
                    continue
                found.append(dict(row))
        summaries = [
            {**{k: row[k] for k in ("id", "version", "method", "evidence", "project_scope")},
             **{k: json.loads(self.ws.read_blob(row["blob"]))[k] for k in ("title", "summary", "tags")},
             "sha256": row["blob"]} for row in sorted(found, key=lambda r: (r["id"], r["version"]))[:limit]]
        return {"query": query, "phase": phase, "matches": (summaries + cases)[:limit]}

    def publish(self, key, project, package):
        from .service import project_for
        required = {"schema_version", "id", "version", "method", "title", "summary", "tags", "applies", "inputs", "outputs",
                    "requires", "phases", "examples", "sources", "validation", "evidence", "rights"}
        if not isinstance(package, dict) or set(package) != required or len(serialize(package)) > 96_000:
            raise WorkbenchError(422, "invalid_method_package", "方法包需要完整的版本、适用条件、阶段、许可和验证资料。")
        if (package["evidence"] not in EVIDENCE or not isinstance(package["phases"], dict)
                or set(package["phases"]) != set(PHASES)
                or any(not isinstance(v, list) or not v or not all(isinstance(s, str) and s.strip() for s in v)
                       for v in package["phases"].values())
                or not isinstance(package["tags"], list) or not all(isinstance(t, str) for t in package["tags"])
                or not isinstance(package["id"], str) or not re.fullmatch(r"[a-z0-9_.-]{1,100}", package["id"])
                or not isinstance(package["version"], str) or not re.fullmatch(r"\d+\.\d+\.\d+", package["version"])):
            raise WorkbenchError(422, "invalid_method_package", "阶段指南、证据标签或版本格式无效。")
        if package["method"] not in {m["id"] for m in self.service.methods()}:
            raise WorkbenchError(422, "method_unavailable", "方法包需要引用已注册执行器。")
        # Maintainer publishing is a user command; Agent only saves project notes.
        with self.ws.media_guard:
            digest = self.ws.put_blob(serialize(package).encode())
            def apply(db):
                project_for(db, project)
                if package["evidence"] in ("locally_verified", "production_verified"):
                    receipts = package["validation"]
                    actual = [db.execute("""SELECT w.id FROM work_orders w JOIN versions v ON v.work_id=w.id
                        WHERE w.id=? AND w.project_id=? AND w.method=? AND w.state='ready'""",
                        (item.get("work_id"), project, package["method"])).fetchone()
                        for item in receipts if isinstance(item, dict) and item.get("work_id")]
                    if not actual or not all(actual):
                        raise WorkbenchError(409, "method_evidence_required", "验证标签需要本项目同工序的真实产物回执。")
                    if package["evidence"] == "production_verified" and not db.execute("""
                        SELECT 1 FROM reviews r JOIN versions v ON v.id=r.version_id JOIN work_orders w ON w.id=v.work_id
                        WHERE w.project_id=? AND w.method=? AND r.verdict='adoptable'""", (project, package["method"])).fetchone():
                        raise WorkbenchError(409, "method_review_required", "实际生产验证还需要明确的产物审阅证据。")
                old = db.execute("SELECT blob FROM method_packages WHERE project_scope=? AND id=? AND version=?",
                                 (project, package["id"], package["version"])).fetchone()
                if old:
                    raise WorkbenchError(409, "immutable_method_package", "已发布版本不可覆盖；请提高版本号。")
                db.execute("INSERT INTO method_packages VALUES(?,?,?,?,?,'active',?,?)",
                           (package["id"], package["version"], project, package["method"], digest, package["evidence"], timestamp()))
                self.index(db, project, package, digest)
                event(db, project, "method.package_published", package["id"], version=package["version"], sha256=digest)
                return {"id": package["id"], "version": package["version"], "sha256": digest, "project_scope": project}
            return self.ws.command(f"{project}.method.publish", key, package, apply)

    def set_default(self, key, project, body):
        from .service import project_for
        self.ensure()
        def apply(db):
            project_for(db, project)
            row = db.execute("SELECT * FROM method_packages WHERE project_scope IN ('',?) AND id=? AND version=? ORDER BY project_scope DESC",
                             (project, body.get("pack_id"), body.get("version"))).fetchone()
            if row is None or row["lifecycle"] != "active" or row["evidence"] not in ("locally_verified", "production_verified"):
                raise WorkbenchError(409, "method_not_verified", "切换默认前需要有效版本及相应验证证据。")
            old = db.execute("SELECT rev FROM method_defaults WHERE project_scope=? AND method=?", (project, row["method"])).fetchone()
            rev = old["rev"] if old else 0
            if body.get("expected_rev") != rev:
                raise WorkbenchError(409, "method_default_changed", "默认方法已变化，请重新读取。", current_rev=rev)
            db.execute("""INSERT INTO method_defaults VALUES(?,?,?,?,?) ON CONFLICT(project_scope,method)
                          DO UPDATE SET pack_id=excluded.pack_id,pack_version=excluded.pack_version,rev=excluded.rev""",
                       (project, row["method"], row["id"], row["version"], rev + 1))
            event(db, project, "method.default_changed", row["method"], pack_id=row["id"], version=row["version"], rev=rev + 1)
            return {"rev": rev + 1, "pack_id": row["id"], "version": row["version"]}
        return self.ws.command(f"{project}.method.default", key, body, apply)

    def retire(self, key, project, body):
        self.ensure()
        def apply(db):
            row = db.execute("SELECT * FROM method_packages WHERE project_scope=? AND id=? AND version=?",
                             (project, body.get("pack_id"), body.get("version"))).fetchone()
            reason = body.get("reason")
            if not row or not isinstance(reason, str) or not reason.strip():
                raise WorkbenchError(422, "invalid_method_retirement", "请选择本项目版本并记录弃用原因。")
            db.execute("UPDATE method_packages SET lifecycle='deprecated' WHERE project_scope=? AND id=? AND version=?",
                       (project, row["id"], row["version"]))
            event(db, project, "method.deprecated", row["id"], version=row["version"], reason=reason[:1000])
            return {"id": row["id"], "version": row["version"], "lifecycle": "deprecated"}
        return self.ws.command(f"{project}.method.retire", key, body, apply)
