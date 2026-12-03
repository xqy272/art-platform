"""Verify a prepared sprite sheet as a playable, fixed Godot attack."""
import argparse
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from zipfile import ZipFile

from PIL import Image

from .production import Production
from .service import ArtService
from .verify_production_demos import load_version
from .workspace import Workspace, serialize, sha

PROBE = '''extends SceneTree
func _initialize() -> void:
    call_deferred("check_playback")
func check_playback() -> void:
    var scene := (load("res://preview.tscn") as PackedScene).instantiate()
    root.add_child(scene)
    var sprite: AnimatedSprite2D = scene.get_node("Asset")
    var emitted: Array = []
    sprite.connect("art_event", func(name: String, _payload: Variant) -> void: emitted.append([name,sprite.frame]))
    var animation_id: StringName = sprite.sprite_frames.get_animation_names()[0]
    if sprite.sprite_frames.get_frame_count(animation_id) != 8:
        push_error("expected eight frames")
        quit(1)
        return
    sprite.play(animation_id)
    var observed: Dictionary = {}
    for i: int in range(93):
        await process_frame
        observed[sprite.frame] = true
    if observed.size() != 8 or sprite.is_playing() or emitted != [["impact",4]] or sprite.offset != Vector2(-220,-395):
        push_error("frames, anchor or event mismatch: " + str([observed,emitted,sprite.offset]))
        quit(1)
        return
    print("ATTACK_PLAYBACK_PASS: eight frames, one impact on frame 5, fixed anchor (220,395)")
    quit(0)
'''


def verify(root, godot):
    service = ArtService(Workspace(root / 'workspace'))
    production = Production(service)
    report_path = root / 'report.json'
    report = json.loads(report_path.read_text(encoding='utf-8'))
    project = report['project_id']

    def step(key, title, method, base, params):
        request = production.submit('first-attack:' + key, project, method, base, params, title='长剑右挥 · ' + title)
        work = service.work(request['id'])
        if work['state'] == 'queued':
            claimed = production.claim()
            assert claimed and claimed['id'] == request['id'], 'Expected an isolated verification workspace'
            production.run(claimed)
            work = service.work(request['id'])
        if work['state'] != 'ready':
            raise RuntimeError(work['error'])
        print(title, work['version_id'], flush=True)
        return work['version_id']

    original = report['works']['image']['version_id']
    transparent = step('alpha', '透明绿幕', 'local.chroma@1', original,
                       {'key':'green', 'threshold':42, 'softness':43, 'despill':1})
    canvas = step('grid', '网格对齐', 'local.canvas@1', transparent, {'width':1776,'height':888,'fit':'pad'})
    sequence = step('sequence', '八帧时序', 'sequence.sheet@1', canvas, {'cell_width':444,'cell_height':444,'count':8,
                    'durations_ms':[150,110,115,100,65,90,135,255],'loop':False,'anchor':[220,395], 'events':[{'name':'impact','frame':4}]})
    clip = load_version(service, sequence)
    frames = clip.metadata['frames']
    bounds = []
    for frame in frames:
        with Image.open(BytesIO(clip.files[frame['file']])) as image:
            box = image.getchannel('A').point(lambda v: 255 if v >= 40 else 0).getbbox()
        if not box or box[0] <= 0 or box[1] <= 0 or box[2] >= 444 or box[3] >= 444:
            raise RuntimeError(f'Visible alpha hits a frame edge: {box}')
        bounds.append(box)
    assert len(frames) == len({frame['sha256'] for frame in frames}) == 8
    (root / 'attack.png').write_bytes(clip.files[clip.metadata['preview_file']])
    export = step('godot-v2', 'Godot 播放工程', 'export.godot@1', sequence, {'name':'Forest Knight Sword Attack','pixel':False})
    package = load_version(service, export).files['godot-project.zip']
    (root / 'first-attack-godot.zip').write_bytes(package)
    engine = root / ('godot-' + sha(package)[:10])
    engine.mkdir(exist_ok=True)
    with ZipFile(BytesIO(package)) as archive:
        for item in archive.infolist():
            target = engine / item.filename
            if not target.resolve().is_relative_to(engine):
                raise ValueError('Unsafe generated engine path')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(item))
    (engine / 'verify_attack.gd').write_text(PROBE, encoding='utf-8')
    logs = []
    user_files = root / 'godot-user-files'
    user_files.mkdir(exist_ok=True)
    child_environment = {**os.environ, 'APPDATA': str(user_files), 'XDG_DATA_HOME': str(user_files)}
    for flags in [('--editor','--import','--quit'), ('--script','res://verify_attack.gd','--fixed-fps','60','--quit-after','140')]:
        completed = subprocess.run([str(godot), '--headless', '--path', str(engine), '--log-file', str(engine/'engine.log'), *flags],
                                   capture_output=True, timeout=90, env=child_environment)
        log = (completed.stdout + completed.stderr).decode('utf-8', errors='replace')
        logs.append(log)
        (root / 'godot.log').write_text('\n'.join(logs), encoding='utf-8')
        if completed.returncode or 'ERROR:' in log:
            raise RuntimeError(log[-2000:])
    if 'ATTACK_PLAYBACK_PASS' not in logs[-1]:
        raise RuntimeError('Godot did not confirm all playback assertions')
    delivery = service.deliver(project, 'first-attack-delivery', sequence)
    (root/'first-attack-frames.zip').write_bytes(service.delivery_zip(delivery['id']))
    report.update(sequence_version=sequence, sequence_frame_bounds=bounds, sequence_ms=clip.metadata['duration_ms'],
                  godot_project_sha256=sha(package), godot_playback='passed', delivery=delivery)
    report_path.write_text(serialize(report) + '\n', encoding='utf-8')
    print('ATTACK_PLAYBACK_PASS', bounds, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--godot', required=True, type=Path)
    args = parser.parse_args()
    verify(args.output.resolve(), args.godot.resolve())
