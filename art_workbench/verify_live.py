"""Explicit live provider acceptance; never runs on import or in unit tests."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

from .agent_runtime import AgentRuntime
from .collaboration import Collaboration
from .connections import Connections
from .production import Production
from .service import ArtService
from .workspace import Workspace, new_id, prepare_root, serialize


def run(args):
    ws = Workspace(prepare_root(args.root))
    service, collab, production = ArtService(ws), None, None
    collab, production = Collaboration(service), Production(service)
    connections = Connections(ws)
    configs = connections.import_legacy("legacy-acceptance-config-v1", args.settings_dir) if args.settings_dir else connections.list()
    case = new_id("case")
    project = service.create_project(case + ":project", "真实连接验收 · " + args.case)["id"]
    source = Path(__file__).with_name("data") / "samples" / "lantern.png"
    imported = service.import_png(project, case + ":import", "提灯参考.png", source.read_bytes())
    result = {"case": args.case, "project_id": project, "started_at": time.time(),
              "configured": [{"kind": c["kind"], "model": c["model"], "protocol": c["protocol"]} for c in configs["connections"]]}
    if args.case == "chat":
        conversation = collab.create(case + ":conversation", project, "真实图像讨论")["id"]
        collab.send(case + ":message", conversation, {
            "text": "请看引用的提灯，仅讨论它的主材质、发光区域和轮廓。三句话内回复，不制作或调用工具。",
            "parent_id": None, "mode": "discuss",
            "refs": [{"version_id": imported["version"]["id"], "purpose": "reference"}],
        })
        runtime = AgentRuntime(service)
        try:
            turn = runtime.claim()
            runtime.run(turn)
        finally:
            runtime.pool.shutdown()
        result["conversation"] = collab.read(conversation)
    elif args.case == "video":
        connection = Connections(ws).selected("video")
        work = production.submit(case + ":video", project, "provider.video@1", imported["version"]["id"], {
            "prompt": "The brass lantern remains stationary and fully visible. Only its candle flame flickers gently. Fixed camera, no zoom, no new objects.",
            "duration_seconds": 5, "resolution": args.video_resolution, "fps": 8, "clip_duration_ms": 2000,
        }, [])
        production.control(case + ":approve", work["id"], {"action": "approve", "proposal_hash": work["proposal_hash"]})
        production.run(production.claim())
        result["work"] = service.work(work["id"])
        result["snapshot"] = service.workbench(project)
    else:
        refs = []
        if args.case == "multi-reference":
            from io import BytesIO
            from PIL import Image, ImageDraw
            for role, design in (("materials", "style"), ("placement", "composition")):
                im = Image.new("RGB", (128, 128), (33, 40, 58))
                draw = ImageDraw.Draw(im)
                if design == "style":
                    draw.rounded_rectangle((36, 22, 96, 105), radius=12, fill=(98, 127, 151), outline=(209, 231, 239), width=4)
                else:
                    draw.rectangle((32, 20, 96, 111), outline=(200, 163, 80), width=3)
                    draw.ellipse((59, 93, 72, 106), fill=(71, 164, 237))
                with BytesIO() as buffer:
                    im.save(buffer, format="PNG")
                    ref = service.import_png(project, case + ":" + role, role + ".png", buffer.getvalue())
                refs.append({"version_id": ref["version"]["id"], "role": role})
        params = {"name": "真实提灯候选", "size": "1024x1024", "quality": "low",
                  "prompt": ("Create a clean 2D game art brass lantern, side view, warm candle light, readable silhouette, "
                             "transparent background, no lettering, no checkerboard. One complete isolated prop.")
                  if args.case == "image" else
                  ("Edit the provided brass lantern. Add one small blue star emblem on its front base. "
                   "Preserve the lantern identity, shape, candle, gold metal, lighting and composition. Do not redraw unrelated parts."
                   + (" In a conflict the original lantern identity and gold metal take priority over every guide. "
                      "Use the blue-gray material guide only for the small emblem, not the brass body. "
                      "Use the drawing only to place the emblem, not as a reference for the silhouette." if refs else ""))}
        work = production.submit(case + ":work", project,
                                 "provider.generate@1" if args.case == "image" else "provider.edit@1",
                                 None if args.case == "image" else imported["version"]["id"], params, refs)
        production.control(case + ":approve", work["id"], {"action": "approve", "proposal_hash": work["proposal_hash"]})
        production.run(production.claim())
        result["work"] = service.work(work["id"])
        result["snapshot"] = service.workbench(project)
    result["finished_at"] = time.time()
    with ws.transaction() as db:
        result["requests"] = [dict(row) for row in db.execute(
            "SELECT e.id,e.operation,e.state,e.provider_id,e.receipt FROM external_requests e "
            "LEFT JOIN work_orders w ON w.id=e.work_id LEFT JOIN chat_turns t ON t.id=e.turn_id "
            "WHERE w.project_id=? OR t.context LIKE ?", (project, "%" + project + "%"),
        )]
    path = ws.root / (case + ".json")
    path.write_text(serialize(result), encoding="utf-8")
    summary = {"case": args.case, "report": str(path), "project_id": project}
    summary["states"] = [r["state"] for r in result.get("conversation", {}).get("turns", [])] if args.case == "chat" else [result["work"]["state"]]
    print(serialize(summary), flush=True)
    return 0 if summary["states"] == (["completed"] if args.case == "chat" else ["ready"]) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Explicit paid acceptance against the configured legacy connections")
    parser.add_argument("--root", type=Path, default=Path(".art-verification") / "provider-acceptance")
    parser.add_argument("--settings-dir", type=Path, help="Explicit source of legacy connection configuration, if needed")
    parser.add_argument("--video-resolution", default="480p")
    parser.add_argument("--case", choices=("chat", "image", "edit", "multi-reference", "video"), required=True)
    raise SystemExit(run(parser.parse_args()))
