"""Execute the same saved Moss Signal handoff in the configured Codex and Claude Code CLIs."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread
from zipfile import ZipFile

from .cli import Client
from .lifecycle import Lifecycle
from .production import ProductionWorker
from .production_demos import demo
from .project_art import add_annotation, prepare_handoff, save_location
from .server import ArtHTTPServer
from .service import ArtService, LocalWorker
from .verify_codex_host import configured
from .verify_production_demos import load_version, playable, verify_godot
from .workspace import Workspace, prepare_root, serialize, sha

TOOLS = ['art_workspace', 'art_handoff', 'art_submit_handoff', 'art_work']
SCOPE = {'kind': 'clip', 'clip_id': 'hit_north', 'first': 3, 'last': 6}


def complete(host, executable, output, port, handoff):
    prompt = (f'This is a 2D art tool acceptance run. Use only the art_workbench MCP tools. '
              f'Read art_workspace (summary), then art_handoff for {handoff}. Submit that handoff exactly once using '
              'art_submit_handoff, with its project and base left as stored. Use command_key moss-signal-lighten-test, '
              'the observed workspace_epoch, and exactly these params: ' + serialize({
                  'operation': 'adjust', 'scope': SCOPE, 'settings': {'brightness': 1.16}}) +
              '. Check art_work once for the returned work ID. Return that ID and its state. Use no other tools.')
    if host == 'codex':
        command = configured(executable, port, TOOLS, ('-C', str(output), '-s', 'read-only',
                             '-c', 'model_reasoning_effort="low"'))
    else:
        settings = output / 'mcp.json'
        settings.write_text(serialize({'mcpServers': {'art_workbench': {'type': 'stdio', 'command': sys.executable,
            'args': ['-X', 'utf8', '-m', 'art_workbench', 'mcp', '--port', str(port)]}}}), encoding='utf-8')
        command = [str(executable), '--print', '--effort', 'low', '--output-format', 'json', '--no-session-persistence',
                   '--strict-mcp-config', '--mcp-config', str(settings), '--tools', '', '--allowedTools',
                   ','.join('mcp__art_workbench__' + tool for tool in TOOLS), '--permission-mode', 'dontAsk']
    try:
        with (output / 'host.jsonl').open('wb') as transcript, (output / 'host.err').open('wb') as errors:
            result = subprocess.run(command, input=prompt.encode('utf-8'), stdout=transcript, stderr=errors, timeout=210)
        return result.returncode
    except subprocess.TimeoutExpired:
        return 124


def verify_hosts(args):
    case = demo(True)
    source = json.loads((args.demo / 'report.json').read_text(encoding='utf-8'))
    package = (args.demo / 'moss-signal-workbench.zip').read_bytes()
    seeds = dict(zip((step['id'] for step in case['steps']), (work['version_id'] for work in source['works'])))
    service = ArtService(Workspace(prepare_root(args.output / 'workspace')))
    projects = {}
    root = args.output / 'game-context'
    root.mkdir()
    for host in ('codex', 'claude'):
        folder = args.output / host
        folder.mkdir()
        # Import an identical historical bundle into a fresh workspace per host. A
        # duplicate package within a workspace returns its original project.
        host_service = ArtService(Workspace(prepare_root(folder / 'source')))
        restored = Lifecycle(host_service).import_project('handoff-import-project', package, f'Moss Signal · {host}')
        packaged = Lifecycle(host_service).export_project(restored['project_id'])
        incoming = Lifecycle(service).import_project('handoff-project-' + host, packaged)
        project = incoming['project_id']
        versions = {name: incoming['id_map'][restored['id_map'][identifier]] for name, identifier in seeds.items()}
        save_location(service, 'set-host-' + host, project, {'game_root': str(root), 'host': host})
        annotation = add_annotation(service, 'moss-note-' + host, versions['hero'],
                                    {'note': '调亮第 3–6 帧，保留脚底、事件和其余动作。', 'location': {**SCOPE, 'kind': 'frames'}})
        handoff = prepare_handoff(service, 'moss-handoff-' + host, project, {'version_id': versions['hero'],
            'method': 'local.refine@1', 'goal': '调亮背向受击指定帧', 'annotation_ids': [annotation['id']]})
        projects[host] = (project, versions, handoff['id'])
    reports = {}
    with ArtHTTPServer(0, service, LocalWorker(service)) as server, ProductionWorker(service):
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with ThreadPoolExecutor() as workers:
                pending = {host: workers.submit(complete, host, getattr(args, host), args.output / host, server.server_port, handoff)
                           for host, (_, _, handoff) in projects.items()}
                for host, (project, versions, handoff) in projects.items():
                    output = args.output / host
                    code = pending[host].result()
                    client = Client(server.server_port)
                    brief = client.read('/api/v2/handoffs/' + handoff)
                    reports[host] = {'exit_code': code, 'handoff': handoff, 'project': project, 'host': brief['host'], 'work_id': brief['work_id']}
                    if code or not brief['work_id']:
                        continue
                    work = client.read('/api/v2/work-orders/' + brief['work_id'])
                    for _ in range(50):
                        if work['state'] not in ('queued', 'running'):
                            break
                        import time
                        time.sleep(.2)
                        work = client.read('/api/v2/work-orders/' + brief['work_id'])
                    reports[host].update(state=work['state'], version=work['version_id'])
                    if work['state'] != 'ready':
                        continue
                    before, after = (load_version(service, identifier) for identifier in (versions['hero'], work['version_id']))
                    paths = [name for name in before.files if name.startswith('clips/') and '/frames/' in name]
                    changed = [name for name in paths if before.files[name] != after.files[name]]
                    expected = {f'clips/hit_north/frames/{index:04d}.png' for index in range(2, 6)}
                    assert len(paths) == 128 and set(changed) == expected
                    clips = {clip['id']: clip for clip in before.metadata['clips']}
                    for clip in after.metadata['clips']:
                        original = clips[clip['id']]
                        assert [frame['duration_ms'] for frame in clip['frames']] == [frame['duration_ms'] for frame in original['frames']]
                        assert clip['anchor'] == original['anchor'] and clip['events'] == original['events']
                    adoption = next(asset['adoption'] for asset in service.workbench(project)['assets'] if any(
                        version['id'] == work['version_id'] for version in asset['versions']))
                    client.write('/api/v2/reviews', 'moss-technical-review-' + host, {'project_id': project,
                        'version_id': work['version_id'], 'verdict': 'adoptable', 'note': '已核对帧哈希、锚点和事件。'})
                    # Fixed package does not require selecting the user's default version.
                    delivery = client.write('/api/v2/deliveries', 'moss-technical-delivery-' + host,
                                            {'project_id': project, 'version_id': work['version_id']})
                    raw = client.read(delivery['download_url'], raw=True)
                    assert sha(raw) == delivery['sha256'] and sha(client.read(delivery['download_url'], raw=True)) == delivery['sha256']
                    (output / 'delivery.zip').write_bytes(raw)
                    versions['hero2'] = work['version_id']
                    if args.godot:
                        files = playable(case, {name: load_version(service, identifier) for name, identifier in versions.items()})
                        verify_godot(args.godot, files, output / 'godot.log')
                    reports[host].update(changed=sorted(changed), preserved=124, anchor_and_events_preserved=True,
                                         fixed_delivery=delivery['sha256'], godot=bool(args.godot), adopted_version=adoption['version_id'])
        finally:
            server.shutdown()
            thread.join(5)
    (args.output / 'report.json').write_text(serialize(reports) + '\n', encoding='utf-8')
    print(serialize(reports), flush=True)
    return 0 if all(report.get('preserved') == 124 for report in reports.values()) else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'demo', 'codex', 'claude'):
        parser.add_argument('--' + name, required=True, type=lambda value: Path(value).resolve())
    parser.add_argument('--godot', type=lambda value: Path(value).resolve())
    parser.add_argument('--authorized', action='store_true', help='Run the actual logged-in hosts')
    options = parser.parse_args()
    if not options.authorized:
        parser.error('--authorized is required to run logged-in hosts')
    options.output.mkdir(parents=True, exist_ok=False)
    raise SystemExit(verify_hosts(options))
