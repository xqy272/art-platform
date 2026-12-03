"""Seed an empty, isolated browser fixture. Never opens the daily workspace."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .agent_runtime import AgentRuntime
from .collaboration import Collaboration
from .connections import Connections
from .naming import repair_generated_names
from .service import ArtService
from .test_task_journeys import TaskJourneys
from .workspace import Workspace, prepare_root, serialize


def seed(root, model_url, revision=False):
    if root.exists() and any(root.iterdir()):
        raise ValueError("Browser fixture requires an empty temporary directory")
    from .test_revision_and_usage import RevisionFlow
    case = RevisionFlow() if revision else TaskJourneys()
    case.ws = Workspace(prepare_root(root))
    case.service = ArtService(case.ws)
    case.collab = Collaboration(case.service)
    case.runtime = AgentRuntime(case.service)
    try:
        case.a = case.service.create_project("browser-journey-project", "角色制作流程验收")["id"]
        if revision:
            from .work_results import WorkResults
            conv, sent, plan, work, digest, _ = case.reviewed_source()
            turn = case.runtime.claim()
            WorkResults(case.service).review(turn, {"work_id": work, "inspection_sha256": digest,
                "outcome": "needs_revision", "note": "primary.png alpha_range=[180,180] version_internal；背景未透明，留白待复查。"}, "browser-known-background-review")
            WorkResults(case.service).park(turn)
        else:
            conv, sent, plan, work, _ = case.fixture(key="browser-journey-fixture", legacy=True)
        repair_generated_names(case.ws)
        continuation = case.collab.send("browser-old-continuation", conv, {"text": "可以继续", "entry_action": "send"})
        turn = case.runtime.claim()
        assistant = case.runtime.create_assistant(turn)
        config = Connections(case.ws).selected("chat", turn["connection_id"], turn["connection_rev"])
        external = case.runtime.external(turn, config, {"fixture": "unconfirmed prior reply"})
        case.runtime.settle(external, "acceptance_unknown", {})
        with case.ws.transaction(write=True) as db:
            db.execute("UPDATE chat_turns SET state='interrupted',error=? WHERE id=?", (serialize({
                "code": "invalid_model_tool_calls", "message": "模型的工具调用标识、顺序或参数无效，整批工具未执行。"}), turn["id"]))
            db.execute("UPDATE messages SET state='interrupted' WHERE id=?", (assistant,))
        Connections(case.ws).save("browser-current-model", {"kind": "chat", "name": "本机验收替身",
            "model": "local-journey-fixture", "base_url": model_url, "is_default": True})
        return {"project": case.a, "conversation": conv, "plan": plan["id"], "work": work,
                "old_turn": continuation["turn_id"], "goal": case.goal}
    finally:
        case.runtime.pool.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--model-url", required=True)
    parser.add_argument("--revision", action="store_true")
    args = parser.parse_args()
    print(json.dumps(seed(args.root, args.model_url, args.revision), ensure_ascii=False))
