"""Cook, review, revise, recover and package two original playable Godot projects."""
from __future__ import annotations

import argparse
import json
from io import BytesIO
import os
from pathlib import Path
import subprocess
import tempfile
import time
from zipfile import ZipFile

from .collaboration import Collaboration
from .lifecycle import Lifecycle
from .pipeline_common import PipelineResult, json_bytes
from .pipeline_export import _zip
from .pipeline_project_cases import combined_project
from .production import Production
from .production_demos import demo
from .service import ArtService
from .workspace import Workspace, new_id, prepare_root, serialize, sha, timestamp

PROBE = '''extends SceneTree
func _initialize() -> void:
    call_deferred("run_probe")
func run_probe() -> void:
    var game := (load("res://acceptance.tscn") as PackedScene).instantiate()
    root.add_child(game)
    for i: int in range(7):
        await physics_frame
    var pixel: bool = game.pixel
    var actor: AnimatedSprite2D = game.sprite
    var count := actor.sprite_frames.get_animation_names().size()
    if count != (32 if pixel else 5):
        push_error("unexpected set of distinct action/direction clips")
        quit(1)
        return
    var tiles: TileMapLayer = game.get_node("terrain/AssetScene/Terrain")
    var cell := Vector2i(0, 0)
    if tiles.get_cell_tile_data(cell).get_collision_polygons_count(0) != 1:
        push_error("engine collision layer not loaded")
        quit(1)
        return
    if pixel:
        game.action_locked = true
        var completed: Array[StringName] = []
        actor.animation_finished.connect(func() -> void: completed.append(actor.animation), CONNECT_ONE_SHOT)
        actor.play(&"hit_north")
        var visited: Dictionary = {}
        for i: int in range(43):
            await process_frame
            if actor.animation != &"hit_north":
                continue
            visited[actor.frame] = true
            if actor.offset != Vector2(-16, -29):
                push_error("hit_north changed the foot anchor")
                quit(1)
                return
        if visited.size() != 6 or completed != [&"hit_north"]:
            push_error("hit_north playback mismatch: " + str([visited,completed]))
            quit(1)
            return
        game.action_locked = false
    Input.action_press("ui_right")
    var origin_x: float = game.player.position.x
    for i: int in range(18):
        await physics_frame
    Input.action_release("ui_right")
    if game.player.position.x <= origin_x:
        push_error("playable movement failed")
        quit(1)
        return
    game.hud.grab_focus()
    if not game.hud.has_focus() or game.hud.get_theme_stylebox("normal").texture == game.hud.get_theme_stylebox("focus").texture:
        push_error("live focus style not exposed")
        quit(1)
        return
    for i: int in range(3):
        game.player.position = game.target_points[i]
        game.player.velocity = Vector2.ZERO
        game._act()
        for j: int in range(42):
            await physics_frame
    if game.signaled.count(true) != 3 or game.event_count != 3:
        push_error("fixed actions did not trigger three gameplay signals")
        quit(1)
        return
    var effect: Node = game.effect.get_node("AssetScene")
    if not effect.has_method("restart_effect"):
        push_error("gameplay cannot retrigger the exported one-shot effect")
        quit(1)
        return
    effect.restart_effect()
    if effect._time_ms != 0.0:
        push_error("effect did not reset to its first phase")
        quit(1)
        return
    print("PLAYABLE_DEMO_PASS: distinct clips, fixed foot anchor, physical movement, collision, HUD focus, three signal events")
    quit(0)
'''


def load_version(service, identifier):
    with service.workspace.transaction() as db:
        row = db.execute("SELECT detail,files FROM version_metadata WHERE version_id=?", (identifier,)).fetchone()
    return PipelineResult({name: service.workspace.read_blob(digest) for name, digest in json.loads(row["files"]).items()},
                          json.loads(row["detail"]))


def check_preserved(versions):
    old, new = versions["hero"], versions["hero2"]
    focus = new.metadata["refinement"]["scope"]
    names = {name for name in old.files if name.startswith("clips/") and "/frames/" in name}
    expected = {f"clips/{focus['clip_id']}/frames/{i - 1:04d}.png" for i in range(focus["first"], focus["last"] + 1)}
    changed = {name for name in names if old.files[name] != new.files[name]}
    assert changed == expected, (changed, expected)
    background = [name for name in versions["backdrop"].files if name.startswith("layers/")]
    assert [name for name in background if versions["backdrop"].files[name] != versions["backdrop2"].files[name]] == ["layers/lamps.png"]
    unchanged_hud = [name for name in versions["hud"].files if name.startswith(("states/", "previews/")) and "focus" not in name]
    for name in unchanged_hud:
        assert versions["hud"].files[name] == versions["hud2"].files[name], name
    return {"actor_retained_frames": len(names) - len(changed), "changed_frame_names": sorted(changed),
            "unchanged_hud_files": len(unchanged_hud), "changed_background_layer": "lamps"}


def playable(case, versions):
    with ZipFile(BytesIO(combined_project(case, versions))) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    scene = files["acceptance.tscn"].decode()
    scene = scene.replace("[gd_scene load_steps=6", "[gd_scene load_steps=7", 1)
    scene = scene.replace('[node name="ProjectAcceptance" type="Node2D"]',
                          '[ext_resource type="Script" path="res://demo_game.gd" id="6"]\n\n'
                          '[node name="ProjectAcceptance" type="Node2D"]\nscript = ExtResource("6")')
    files["acceptance.tscn"] = scene.encode()
    files["demo_game.gd"] = Path(__file__).with_name("demo_game.gd").read_bytes()
    facts = {"title": case["name"], "width": case["width"], "height": case["height"], "pixel": case["pixel"]}
    files["demo.json"] = json_bytes(facts)
    files["signal-beacon.png"] = case["inputs"]["beacon"]
    files["README.txt"] = ("Open project.godot with Godot 4.7.2 and press F5.\n"
                           "Arrows move; Enter near each beacon to signal it; R restarts.\n"
                           "Lantern Station: Up jumps. Moss Signal: eight directional motion.\n"
                           "The assets and source recipe folders are bundled. This is a short playable art study.\n").encode()
    if case["pixel"]:
        config = files["project.godot"].decode().replace("[rendering]", 'window/stretch/mode="viewport"\n'
            'window/stretch/scale_mode="integer"\nwindow/size/window_width_override=640\nwindow/size/window_height_override=480\n\n[rendering]')
        files["project.godot"] = config.encode()
    files["verify_playable.gd"] = PROBE.encode()
    return files


def verify_godot(exe, data, output):
    logs = []
    with tempfile.TemporaryDirectory(prefix="art-complete-godot-") as temp:
        root = Path(temp)
        for name, raw in data.items():
            path = root / name
            assert path.resolve().is_relative_to(root.resolve())
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        for flags in (("--editor", "--import", "--quit"), ("--script", "res://verify_playable.gd", "--fixed-fps", "60", "--quit-after", "300")):
            result = subprocess.run([str(exe), "--headless", "--path", str(root), "--log-file", str(root / "engine.log"), *flags], capture_output=True,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0, timeout=80)
            log = (result.stdout + result.stderr).decode("utf-8", errors="replace")
            logs.append(log)
            output.write_text("\n".join(logs), encoding="utf-8")
            if result.returncode or "SCRIPT ERROR" in log or "ERROR:" in log:
                raise RuntimeError(f"Godot verification failed; see {output}\n{log[-4500:]}")
        if "PLAYABLE_DEMO_PASS" not in logs[-1]:
            raise RuntimeError("Godot ran but did not reach all playability assertions")


def cook(root, case, godot):
    folder = root / case["id"]
    folder.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    service = ArtService(Workspace(prepare_root(folder / "workspace")))
    p = Production(service)
    project = service.create_project("demo-create-project", case["name"])["id"]
    c = Collaboration(service)
    c.publish_spec("demo-style-revision", project, "固定灯色与冷底；保留角色手持不对称、独立动作与输入焦点。", 0)
    first = c.create("demo-first-conversation", project, "母版与成套制作")["id"]
    c.send("demo-original-brief", first, {"text": "三处信标、成套角色环境和界面；按原画幅、动作方向与支点交付。", "mode": "discuss"})
    assets, work_records, version_ids = {}, [], {}
    for name, data in case["inputs"].items():
        assets[name] = service.import_png(project, "demo-src-" + name, name + ".png", data)["version"]["id"]
    for step in case["steps"]:
        base = version_ids.get(step.get("base"))
        refs = [{"role": role, "version_id": assets[source]} for role, source in step["inputs"].items()]
        if step["method"] == "terrain.map@1":
            base = assets["surface"]
            refs = []
        work = p.submit("demo-step-" + step["id"], project, step["method"], base, step["params"], refs)
        p.run(p.claim())
        observed = service.work(work["id"])
        work_records.append({k: observed[k] for k in ("id", "state", "method", "version_id")})
        if observed["state"] != "ready":
            raise RuntimeError(serialize(observed))
        version_ids[step["id"]] = observed["version_id"]
    # Reopen the store to model a later review session without advancing the clock.
    service = ArtService(Workspace(service.workspace.root))
    c = Collaboration(service)
    follow = c.create("demo-review-conversation", project, "固定反馈与验片")["id"]
    c.send("demo-review-brief", follow, {"text": "检查指定动作、灯塔中景和聚焦状态；其它保留。",
        "mode": "discuss", "refs": [{"version_id": version_ids[v], "purpose": "base"} for v in ("hero2", "backdrop2", "hud2")]})
    versions = {key: load_version(service, version) for key, version in version_ids.items()}
    checks = check_preserved(versions)
    adopted = []
    artifacts = {}
    for slot, name in case["engine_slots"].items():
        selected = version_ids[name]
        with service.workspace.transaction(write=True) as db:
            version = db.execute("SELECT asset_id FROM versions WHERE id=?", (selected,)).fetchone()
            # This is a technical acceptance verdict; independent artistic review is separate.
            db.execute("INSERT INTO reviews VALUES(?,?,'adoptable',?,'{}',?)",
                       (new_id("review"), selected, "本次仅核对技术保持与引擎回执。", timestamp()))
        adopted.append(service.adopt(version["asset_id"], "demo-adopt-" + slot, selected, 0))
        pack = service.deliver(project, "demo-deliver-" + slot, selected)
        package_bytes = service.delivery_zip(pack["id"])
        assert sha(package_bytes) == pack["sha256"]
        artifacts[slot] = {"version_id": selected, "delivery_id": pack["id"], "sha256": pack["sha256"]}
    files = playable(case, versions)
    verify_godot(godot, files, folder / "godot.log")
    engine = _zip(files)
    (folder / (case["id"] + "-godot.zip")).write_bytes(engine)
    lifecycle = Lifecycle(service)
    portable = lifecycle.export_project(project)
    (folder / (case["id"] + "-workbench.zip")).write_bytes(portable)
    transferred = ArtService(Workspace(prepare_root(folder / "transferred")))
    incoming = Lifecycle(transferred).import_project("demo-project-transfer", portable)
    assert incoming["dispatch_resumed"] is False
    for pack in artifacts.values():
        received_id = incoming["id_map"][pack["delivery_id"]]
        assert sha(transferred.delivery_zip(received_id)) == pack["sha256"]
    assert Production(transferred).claim() is None
    backup = lifecycle.backup()
    restored = lifecycle.restore(backup, folder / "restored")
    receiver = ArtService(Workspace(Path(restored["data_root"])))
    for pack in artifacts.values():
        assert sha(receiver.delivery_zip(pack["delivery_id"])) == pack["sha256"]
    report = {
        "title": case["name"], "project_id": project, "pixel": case["pixel"], "source": case["source"],
        "inputs": {key: sha(raw) for key, raw in case["inputs"].items()},
        "source_conversation": first, "review_conversation": follow, "works": work_records, "checks": checks,
        "engine_version": subprocess.check_output([str(godot), "--version"], text=True).strip(),
        "engine": "native player: animation, movement, collision, focus and three beacons",
        "engine_zip_sha256": sha(engine), "portable_zip_sha256": sha(portable), "fixed_deliveries": artifacts,
        "technical_adoptions": adopted, "model_requests": 0, "active_seconds_measured_by_harness": round(time.monotonic() - started, 3),
        "project_transfer": {"project_id": incoming["project_id"], "delivery_bytes_preserved": True, "dispatch_resumed": False},
        "review_limits": "Same-session reopened database; calendar-day and independent human review remain pending.",
    }
    (folder / "report.json").write_text(serialize(report), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--godot", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for pixel in (False, True):
        report = cook(args.output.resolve(), demo(pixel), args.godot.resolve())
        print(serialize({k: report[k] for k in ("title", "engine_zip_sha256", "portable_zip_sha256", "checks", "engine_version")}))


if __name__ == "__main__":
    main()
