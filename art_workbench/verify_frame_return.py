"""Round-trip externally modified Moss Signal frames through the CLI and Godot."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread
import time

from .lifecycle import Lifecycle
from .pipeline_export import _zip
from .production import ProductionWorker
from .production_demos import demo
from .project_art import add_annotation, prepare_handoff
from .server import ArtHTTPServer
from .service import ArtService, LocalWorker
from .verify_production_demos import load_version, playable, verify_godot
from .workspace import Workspace, prepare_root, serialize, sha


def verify(sample, output, ffmpeg, godot):
    case = demo(True)
    report = json.loads((sample / 'report.json').read_text(encoding='utf-8'))
    sources = (sample / 'moss-signal-workbench.zip').read_bytes()
    root = prepare_root(output / 'workspace')
    service = ArtService(Workspace(root))
    imported = Lifecycle(service).import_project('roundtrip-import-moss', sources)
    project = imported['project_id']
    versions = {step['id']: imported['id_map'][run['version_id']] for step,run in zip(case['steps'],report['works'])}
    base = load_version(service, versions['hero'])
    scope = {'kind':'clip','clip_id':'hit_north','first':3,'last':6}
    note = add_annotation(service,'moss-return-annotation',versions['hero'],
                          {'note':'外修第 3–6 帧亮度，保留原脚底和其他动作。','location':{**scope,'kind':'frames'}})
    handoff = prepare_handoff(service,'moss-return-handoff',project,{'version_id':versions['hero'],
        'method':'local.refine@1','goal':'导回四张外部改好的帧','annotation_ids':[note['id']]})
    originals = output/'original'
    originals.mkdir()
    edited = output/'retouched'
    edited.mkdir()
    edited_paths = {}
    for frame in range(3,7):
        name=f'{frame:02}.png'
        original=originals/name
        original.write_bytes(base.files[f'clips/hit_north/frames/{frame-1:04d}.png'])
        changed=edited/name
        subprocess.run([str(ffmpeg),'-nostdin','-hide_banner','-loglevel','error','-i',str(original),
                        '-vf','format=rgba,colorchannelmixer=rr=1.18:gg=1.18:bb=1.18',
                        '-frames:v','1','-threads','1',str(changed)],check=True,timeout=30,capture_output=True)
        edited_paths[frame]=changed

    def start(store):
        worker = LocalWorker(store)
        server = ArtHTTPServer(0,store,worker)
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        return server,thread

    def cli(server,*args):
        command=[sys.executable,'-X','utf8','-m','art_workbench','cli','--port',str(server.server_port),*map(str,args)]
        completed=subprocess.run(command,timeout=15,capture_output=True)
        if completed.returncode:
            raise RuntimeError(completed.stderr.decode('utf-8','replace'))
        return json.loads(completed.stdout)

    server,thread=start(service)
    try:
        with ProductionWorker(service):
            refs=[]
            for frame,path in edited_paths.items():
                item=cli(server,'import-png',project,path,'--key',f'moss-revision-frame-{frame}')
                refs.append({'role':f'edited_{frame}','version_id':item['version']['id']})
            params={'operation':'replace','scope':scope,'settings':{}}
            receipt=cli(server,'submit-handoff',handoff['id'],'--params',serialize(params),'--refs',serialize(refs),
                        '--key','moss-roundtrip-submit')
            for _ in range(40):
                work=cli(server,'work',receipt['id'])
                if work['state'] not in ('queued','running'):
                    break
                time.sleep(.15)
            assert work['state']=='ready',work
            candidate=load_version(service,work['version_id'])
            originals_by_clip={item['id']:item for item in base.metadata['clips']}
            for clip in candidate.metadata['clips']:
                old=originals_by_clip[clip['id']]
                assert clip['anchor']==old['anchor'] and clip['events']==old['events']
                assert [f['duration_ms'] for f in clip['frames']]==[f['duration_ms'] for f in old['frames']]
            paths=[path for path in base.files if path.startswith('clips/') and '/frames/' in path]
            changed=[path for path in paths if candidate.files[path]!=base.files[path]]
            assert len(paths)==128 and set(changed)=={f'clips/hit_north/frames/{i:04}.png' for i in range(2,6)}
            snapshot=cli(server,'snapshot',project)
            asset=next(asset for asset in snapshot['assets'] if any(v['id']==work['version_id'] for v in asset['versions']))
            if work['version_id'] != asset['adoption']['version_id']:
                cli(server,'adopt',asset['id'],work['version_id'],'--expected-rev',asset['adoption']['adoption_rev'],
                    '--key','moss-roundtrip-adopt')
            delivery=cli(server,'export',project,work['version_id'],'--key','moss-roundtrip-export')
            cli(server,'download',delivery['id'],output/'fixed-delivery.zip')
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()

    server,thread=start(ArtService(Workspace(root)))
    try:
        reopened=cli(server,'work',work['id'])
        assert reopened['version_id']==work['version_id']
        recovered=cli(server,'download',delivery['id'],output/'fixed-delivery-restored.zip')
        assert recovered['sha256']==delivery['sha256']
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()

    versions['hero2']=work['version_id']
    engine_files=playable(case,{name:load_version(service,identifier) for name,identifier in versions.items()})
    verify_godot(godot,engine_files,output/'godot.log')
    engine_package=_zip(engine_files)
    (output/'moss-signal-roundtrip-godot.zip').write_bytes(engine_package)
    result={'changed_frames':sorted(changed),'unchanged_frames':124,'four_external_ffmpeg_processes':True,
            'anchors_and_event_frames_preserved':True,'godot_zip_sha256':sha(engine_package),
            'fixed_delivery_sha256':delivery['sha256'],'fixed_delivery_recovered':True,'work_id':work['id'],
            'version_id':work['version_id'],'new_external_model_requests':0}
    (output/'report.json').write_text(serialize(result)+'\n',encoding='utf-8')
    print(serialize(result),flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('sample','output','ffmpeg','godot'):
        parser.add_argument('--'+name,required=True,type=lambda value:Path(value).resolve())
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    verify(args.sample,args.output,args.ffmpeg,args.godot)
