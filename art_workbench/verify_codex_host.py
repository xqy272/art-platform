"""Opt-in real Codex/MCP acceptance. Uses a fresh workspace and synthetic art only."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import os
import subprocess
import sys
from threading import Thread
import time
from unittest.mock import patch

from .agent_runtime import AgentRuntime
from .collaboration import Collaboration
from .connections import Connections
from .pipeline_project_cases import _pixel_character
from .plans import Plans
from .production import Production, ProductionWorker
from .server import ArtHTTPServer
from .service import ArtService, LocalWorker
from .workspace import Workspace, prepare_root, serialize, sha


def configured(executable, tcp_port, tool_names, extra=()):
    settings = {"command": Path(sys.executable).as_posix(),
                "args": ["-X", "utf8", "-m", "art_workbench", "mcp", "--port", str(tcp_port)],
                "cwd": Path.cwd().as_posix(), "enabled_tools": tool_names, "startup_timeout_sec": 20, "tool_timeout_sec": 45}
    values = ", ".join(k + " = " + json.dumps(v, ensure_ascii=False) for k, v in settings.items())
    return [str(executable), "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check", "--json",
            "-c", "mcp_servers.art_workbench={" + values + "}", *extra, "-"]


def run_host(args, port, phase, prompt, tools):
    command = configured(args.codex, port, tools, ("-C", str(args.output), "--approve-for-me"))
    with (args.output / f"{phase}.jsonl").open("wb") as out, (args.output / f"{phase}.err").open("wb") as err:
        result = subprocess.run(command, input=prompt.encode(), stdout=out, stderr=err, timeout=150,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    return result.returncode


def make_base(service, project):
    refs, clips = [], []
    for action, direction in (("hit", "north"), ("hit", "east"), ("walk", "north")):
        names = []
        for pos in range(6):
            name = f"{action}_{direction}_{pos}"
            raw = _pixel_character(direction, "interact" if action == "hit" else "walk", pos % 2, pos == 3)
            data = service.import_png(project, "host-frame-" + name, name + ".png", raw)
            refs.append({"role": name, "version_id": data["version"]["id"]})
            names.append(name)
        clips.append({"id": action + "_" + direction, "action": action, "direction": direction,
                      "frames": names, "durations_ms": [60, 90, 100, 130, 160, 200], "anchor": [16, 29]})
    p = Production(service)
    work = p.submit("host-fixture-character", project, "character.clips@1", None,
                    {"identity": "Synthetic lantern hero", "asymmetric": True, "clips": clips}, refs)
    p.run(p.claim())
    return service.work(work["id"])["version_id"]


def internal(service, project, base, params):
    ws = service.workspace
    Connections(ws).save("host-internal-connector", {"kind": "chat", "name": "Offline test model", "model": "fixture",
        "base_url": "http://127.0.0.1:9"})
    c = Collaboration(service)
    conv = c.create("host-internal-conversation", project, "同题正常发送")["id"]
    text = "请只修背向受击第 3–6 帧，亮度 1.25，其它动作与方向保持"
    c.send("host-internal-normal", conv, {"text": text, "entry_action": "send", "refs": [{"version_id": base, "purpose": "base"}]})
    runtime = AgentRuntime(service)
    def transport(*args, **kwargs):
        return {"output": [{"type": "function_call", "name": "propose_plan", "call_id": "fixed-hit-range",
                            "arguments": serialize({"user_quote": text, "method": "local.refine@1", "base_version_id": base,
                                                    "params": params})}]}
    try:
        with patch.object(Connections, "http", transport):
            runtime.run(runtime.claim())
    finally:
        runtime.pool.shutdown()
    plan = c.read(conv)["turns"][0]["plan"]
    data = Plans(service).decide("host-internal-scope-confirm", plan["id"], {
        "action": "confirm", "plan_rev": plan["rev"], "proposal_hash": plan["proposal_hash"]})
    work = data["steps"][0]["work_id"]
    p = Production(service)
    p.run(p.claim())
    item = service.work(work)
    assert item["state"] == "ready", item
    return item


def review_existing(args):
    """Reopen the actual Codex result in Edge, then export through the CLI."""
    report = json.loads((args.output / "report.json").read_text(encoding="utf-8"))
    service = ArtService(Workspace(args.output / "workspace"))
    version = report["version_id"]
    with service.workspace.transaction() as db:
        asset = db.execute("SELECT asset_id FROM versions WHERE id=?", (version,)).fetchone()[0]
    with ArtHTTPServer(0, service, LocalWorker(service)) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            data = {"origin": server.url, "project_id": report["project_id"], "asset_id": asset,
                    "version_id": version, "work_id": report["external_work_id"],
                    "delivery": report["deliveries"][0], "output": str(args.output)}
            result = subprocess.run(["node", str(Path(__file__).parent / "web/verify-existing-work.mjs")],
                                    input=serialize(data).encode(), capture_output=True, timeout=90,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            (args.output / "browser.log").write_bytes(result.stdout + result.stderr)
            if result.returncode:
                raise RuntimeError("External result browser review failed; see browser.log")
            command = [sys.executable, "-X", "utf8", "-m", "art_workbench", "cli", "--port", str(server.server_port),
                       "export", report["project_id"], version, "--key", "codex-browser-cli-fixed-export"]
            result = subprocess.run(command, capture_output=True, timeout=20,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            result.check_returncode()
            delivery = json.loads(result.stdout)
            assert delivery["sha256"] == report["deliveries"][0]["sha256"]
            snapshot = service.workbench(report["project_id"])
            adopted = next(a["adoption"] for a in snapshot["assets"] if a["id"] == asset)
            assert adopted["version_id"] == version
            assert len([w for w in snapshot["work"] if w["method"] == "local.refine@1"]) == 2
            report.update(browser_review=True, browser_adoption=adopted, post_adoption_cli_export=delivery)
            (args.output / "report.json").write_text(serialize(report), encoding="utf-8")
            print(serialize({"passed": True, "browser_adoption": adopted,
                             "cli_sha256_unchanged": delivery["sha256"]}))
            return 0
        finally:
            server.shutdown()
            thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--authorized", action="store_true")
    parser.add_argument("--review-existing", action="store_true")
    args = parser.parse_args()
    args.output = args.output.resolve()
    if args.review_existing:
        return review_existing(args)
    if not args.authorized:
        parser.error("Real Codex requests require explicit task authorization")
    if not args.codex:
        parser.error("--codex is required for real host requests")
    args.output.mkdir(parents=True, exist_ok=True)
    service = ArtService(Workspace(prepare_root(args.output / "workspace")))
    project = service.create_project("codex-host-fixture", "Synthetic external Agent acceptance")["id"]
    base = make_base(service, project)
    params = {"operation": "adjust", "scope": {"kind": "clip", "clip_id": "hit_north", "first": 3, "last": 6},
              "settings": {"brightness": 1.25}}
    internal_work = internal(service, project, base, params)
    worker = LocalWorker(service)
    with ArtHTTPServer(0, service, worker) as server, worker, ProductionWorker(service):
        serving = Thread(target=server.serve_forever, daemon=True)
        serving.start()
        try:
            real = ("Use only the supplied art_workbench MCP tools. No shell, no other APIs, no image/video generation. "
                    f"All IDs belong to a synthetic test. Project: {project}. Base version: {base}. ")
            task = (real + "Read art_workspace and search project art_method_stage for local.refine@1, then submit exactly once "
                    "using art_submit and the workspace epoch; this test is already authorized. "
                    "Use method local.refine@1, command_key codex-host-hit-north-3-6, no refs, and exact params: "
                    + serialize(params) + ". Return the work ID, and do not adopt, export or resubmit.")
            submit_exit = run_host(args, server.server_port, "submit", task,
                                   ["art_workspace", "art_method_stage", "art_submit"])
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                works = [x for x in service.workbench(project)["work"] if x["method"] == "local.refine@1"
                         and x["id"] != internal_work["id"]]
                if works and all(w["state"] in ("ready", "failed") for w in works):
                    break
                time.sleep(.1)
            report = {"host": subprocess.check_output([str(args.codex), "--version"], text=True).strip(),
                      "project_id": project, "base_version_id": base, "submit_exit": submit_exit,
                      "internal_work_id": internal_work["id"], "external": works}
            (args.output / "report.json").write_text(serialize(report), encoding="utf-8")
            if submit_exit or len(works) != 1 or works[0]["state"] != "ready":
                print(serialize({"passed": False, "submit_exit": submit_exit, "external_count": len(works)}))
                return 1
            external = works[0]
            test_versions = {w["id"]: w["version_id"] for w in (internal_work, external)}
            files = {}
            for version in (base, *test_versions.values()):
                with service.workspace.transaction() as db:
                    meta = db.execute("SELECT files FROM version_metadata WHERE version_id=?", (version,)).fetchone()
                files[version] = {k: v for k, v in json.loads(meta["files"]).items() if k.startswith("clips/") and "/frames/" in k}
            changed = {k for k in files[base] if files[base][k] != files[external["version_id"]][k]}
            assert changed == {f"clips/hit_north/frames/{i:04d}.png" for i in range(2, 6)}, changed
            assert files[internal_work["version_id"]] == files[external["version_id"]]
            follow = (real + f"Reconnect to existing work {external['id']}. Read art_workspace for workspace_epoch. Call art_work and art_version for version "
                      f"{external['version_id']}. Record art_review for the exact fixed version, verdict adoptable for "
                      "technical timing/preservation only, note 'Synthetic technical verification', region "
                      '{"kind":"frames","first":3,"last":6}, command_key codex-host-review-v1. '
                      "Then use art_export with command_key codex-host-export-v1. Report the stable work/receipt IDs. "
                      "Do not create another work and do not change adoption.")
            reopen = run_host(args, server.server_port, "reconnect", follow,
                              ["art_workspace", "art_work", "art_version", "art_review", "art_export"])
            snap = service.workbench(project)
            report.update(reconnect_exit=reopen, changed_frames=sorted(changed), both_entry_frames_identical=True,
                          external_work_id=external["id"], version_id=external["version_id"], deliveries=snap["deliveries"])
            for delivery in report["deliveries"]:
                assert sha(service.delivery_zip(delivery["id"])) == delivery["sha256"]
            (args.output / "report.json").write_text(serialize(report), encoding="utf-8")
            (args.output / "workspace-url.txt").write_text(server.url, encoding="utf-8")
            passed = not reopen and bool(report["deliveries"])
            print(serialize({"passed": passed, "submit_exit": submit_exit, "reconnect_exit": reopen,
                             "external_work_id": external["id"], "changed_frames": len(changed), "output": str(args.output)}))
            return 0 if passed else 1
        finally:
            server.shutdown()
            serving.join()


if __name__ == "__main__":
    raise SystemExit(main())
