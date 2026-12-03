"""Translate verified file problems into repair work, not raw log UI."""
import re


def technical_issues(metadata, params):
    observed = metadata.get("quality_report", {}).get("image", {})
    alpha = metadata.get("technical", {}).get("alpha_range") or observed.get("alpha_range")
    transparent = params.get("background") == "transparent" or bool(re.search(
        r"真透明|透明(?:背景|底|画布)|透明\s*PNG", str(params.get("prompt", "")), re.I))
    issues = []
    if transparent and isinstance(alpha, list) and len(alpha) == 2 and alpha[0] > 0:
        issues.append({"code": "background_not_transparent", "requires_resolution": True,
            "summary": "背景还没有真正透明，暂时不能直接作为透明动画帧使用。",
            "next_step": "保留已有姿态，先处理背景，再拆帧并检查边缘、留白和动作衔接。"})
    if observed.get("empty"):
        issues.append({"code": "empty_result", "requires_resolution": True,
            "summary": "这版没有可见画面，需要恢复有效内容。", "next_step": "核对原图与制作输入，保留已有成果后修复。"})
    return issues
