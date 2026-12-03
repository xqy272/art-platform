"""Check project art contracts independently of the browser and paid hosts."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from .connections import Connections
from .collaboration import Collaboration
from .errors import WorkbenchError
from .lifecycle import Lifecycle
from .pipeline_common import png
from .production import Production
from .project_art import (add_annotation, handoff_for, prepare_action, prepare_handoff, project_art, record_setting_review,
                          save_location, submit_handoff)
from .service import ArtService
from .workspace import Workspace, prepare_root


class ProjectArt(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.service = ArtService(Workspace(prepare_root(self.root / 'workspace')))
        self.project = self.service.create_project('art-project-create', '待做素材')['id']

    def test_published_note_and_finished_handoff_transfer_without_new_work(self):
        raw = png(Image.new('RGBA', (12, 12), (82, 40, 67, 255)))
        original = self.service.import_png(self.project, 'art-project-original', '姿势.png', raw)['version']
        version = original['id']
        note = add_annotation(self.service, 'art-annotation-first', version, {
            'note':'改这个区域\n保留边缘', 'location':{'kind':'region','x':2,'y':3,'width':7,'height':7}})
        body = {'version_id':version,'goal':'局部调亮','annotation_ids':[note['id']],'method':'local.refine@1'}
        handoff = prepare_handoff(self.service, 'art-handoff-first', self.project, body)
        params = {'operation':'adjust','scope':{'kind':'image','region':{'x':2,'y':3,'width':7,'height':7}},'settings':{'brightness':1.23}}
        work = submit_handoff(self.service, handoff['id'], params, 'mcp')
        self.assertEqual(submit_handoff(self.service, handoff['id'], params, 'cli')['id'], work['id'])
        with self.assertRaises(WorkbenchError):
            submit_handoff(self.service, handoff['id'], {**params,'settings':{'brightness':2}}, 'mcp')
        production = Production(self.service)
        production.run(production.claim())
        result = self.service.work(work['id'])
        self.assertEqual(result['state'],'ready', result)
        self.assertEqual(result['context']['handoff']['transport'],'mcp')
        self.assertNotEqual(self.service.version_media(result['version_id']),raw)
        target = ArtService(Workspace(prepare_root(self.root / 'transferred')))
        moved = Lifecycle(target).import_project('art-project-transfer', Lifecycle(self.service).export_project(self.project))
        self.assertFalse(moved['dispatch_resumed'])
        self.assertIsNone(Production(target).claim())
        with target.workspace.transaction() as db:
            incoming=handoff_for(db,moved['id_map'][handoff['id']])
            self.assertEqual(incoming['work_id'],moved['id_map'][work['id']])
            self.assertEqual(incoming['annotations'][0]['id'],moved['id_map'][note['id']])
            self.assertEqual(db.execute('SELECT destination_id FROM imported_links WHERE source_id=?',(version,)).fetchone()[0],moved['id_map'][version])

    def test_one_approved_image_request_yields_playable_frames_for_supported_sheet(self):
        connections = Connections(self.service.workspace)
        connections.save('test-image-config',{ 'kind':'image','name':'Fixture','model':'sheet-fixture','base_url':'http://127.0.0.1:9' })
        sheet = Image.new('RGB',(128,64),'#00FF00')
        draw = ImageDraw.Draw(sheet)
        for index in range(8):
            x,y=(index%4)*32,(index//4)*32
            draw.rectangle((x+6+index,y+7,x+20+index,y+27), fill='#A77138')
        encoded = base64.b64encode(png(sheet)).decode()
        production = Production(self.service)
        work = prepare_action(self.service,'action-brief-first',self.project,{'goal':'长剑向右挥击并收势'})
        self.assertEqual(work['state'],'waiting_approval')
        production.control('action-brief-approved',work['id'],{'action':'approve','proposal_hash':work['proposal_hash']})
        with patch.object(Connections,'http',return_value={'data':[{'b64_json':encoded}],'id':'example-image-call'}) as api:
            production.run(production.claim())
        self.assertEqual(api.call_count,1)
        result=self.service.work(work['id'])
        asset=next(item for item in self.service.workbench(self.project)['assets'] if item['versions'][0]['id']==result['version_id'])
        manifest=asset['versions'][0]['manifest']
        self.assertEqual(manifest['action_sheet']['state'],'playable')
        self.assertEqual(manifest['action_sheet']['grid'],[4,2])
        self.assertEqual(len(manifest['frames']),8)
        self.assertIsNone(asset['adoption']['version_id'])

    def test_game_delivery_detects_changed_file_and_keeps_or_replaces_it_explicitly(self):
        from .game_delivery import apply_delivery, compare, preview

        game=self.root/'game'
        game.mkdir()
        save_location(self.service,'choose-game-folder',self.project,{'game_root':str(game)})
        first=png(Image.new('RGBA',(12,12),'#DAB455'))
        manual=png(Image.new('RGBA',(12,12),'#713860'))
        imported=self.service.import_png(self.project,'ingest-export-asset','道具.png',first)
        delivery=self.service.deliver(self.project,'freeze-export-asset',imported['version']['id'])
        second=self.service.import_png(self.project,'ingest-export-asset-2','环境.png',first)
        other=self.service.deliver(self.project,'freeze-export-asset-2',second['version']['id'])
        body={'folder':'art/workbench','delivery_ids':[delivery['id'],other['id']]}
        plan=preview(self.service,self.project,body)
        self.assertEqual({item['state'] for item in plan['files']},{'add'})
        self.assertEqual(len(plan['parts']),2)
        apply_delivery(self.service,'install-exports-in-game',self.project,{**body,'preview_hash':plan['preview_hash']})
        same=preview(self.service,self.project,body)
        entry=next(item for item in same['files'] if item['delivery_id']==delivery['id'] and item['path'].endswith('asset/output.png'))
        target=game/entry['path']
        target.write_bytes(manual)
        with self.assertRaises(WorkbenchError) as failure:
            apply_delivery(self.service,'stale-game-export',self.project,{**body,'preview_hash':same['preview_hash']})
        self.assertEqual(failure.exception.code,'game_export_changed')
        conflict=preview(self.service,self.project,body)
        self.assertEqual([item['path'] for item in conflict['files'] if item['state']=='conflict'],[entry['path']])
        compare_request={**body,'preview_hash':conflict['preview_hash'],'path':entry['path']}
        pictures=compare(self.service,self.project,compare_request)
        self.assertTrue(pictures['current'].startswith('data:image/png;base64,'))
        self.assertNotEqual(pictures['current'],pictures['incoming'])
        apply_delivery(self.service,'keep-manual-game-output',self.project,{**body,'preview_hash':conflict['preview_hash'],
                       'choices':{entry['path']:'keep'}})
        self.assertEqual(target.read_bytes(),manual)
        apply_delivery(self.service,'replace-manual-game-output',self.project,{**body,'preview_hash':conflict['preview_hash'],
                       'choices':{entry['path']:'replace'}})
        self.assertEqual(target.read_bytes(),first)

    def test_new_character_setting_lists_only_fixed_old_references(self):
        from .batch_intake import classify_batch
        raw=png(Image.new('RGBA',(12,12),'#A27740'))
        image=self.service.import_png(self.project,'character-setup-import','苔铃设定.png',raw)
        classify_batch(self.service,self.project,'classify-character-design',{
            'assets':[{'id':image['asset_id'],'expected_rev':0}],'category':'design'})
        source=image['version']['id']
        p=Production(self.service)
        work=p.submit('derive-old-character-reference',self.project,'local.resize@1',None,
            {'width':8,'height':8},[{'role':'source','version_id':source}],title='苔铃 · 头像')
        p.run(p.claim())
        affected=self.service.work(work['id'])['version_id']
        self.assertEqual(project_art(self.service,self.project)['setting_impacts'],[])
        revision=self.service.crop(self.project,'crop-current-setting',source,{'x':0,'y':0,'width':10,'height':10})
        self.service.render_crop(self.service.claim_crop())
        current=self.service.work(revision['id'])['version_id']
        self.service.adopt(image['asset_id'],'adopt-current-setting',current,0)
        impacts=project_art(self.service,self.project)['setting_impacts']
        self.assertEqual([(row['setting_version_id'],row['affected_version_id']) for row in impacts],[(current,affected)])
        record_setting_review(self.service,'keep-old-headshot',self.project,
            {'setting_version_id':current,'affected_version_id':affected,'decision':'keep'})
        self.assertEqual(project_art(self.service,self.project)['setting_impacts'][0]['decision'],'keep')

    def test_reference_use_can_be_updated_without_replacing_the_bound_version(self):
        raw=png(Image.new('RGBA',(16,16),'#83647D'))
        version=self.service.import_png(self.project,'reference-choice-image','参考.png',raw)['version']['id']
        collaboration=Collaboration(self.service)
        drawn={'x':1,'y':1,'width':9,'height':9}
        pose=collaboration.add_reference('choose-pose-reference',self.project,version,'姿势',scope={'region':drawn})
        material=collaboration.add_reference('choose-material-reference',self.project,version,'材质')
        collaboration.update_reference('update-reference-use',self.project,material['id'],{'purpose':'风格','note':'保留轮廓'})
        collaboration.update_reference('remove-reference-use',self.project,pose['id'],{'action':'remove'})
        remaining=collaboration.references(self.project)['references']
        self.assertEqual([(item['id'],item['version_id'],item['purpose']) for item in remaining],[(material['id'],version,'风格')])
        self.assertEqual(self.service.version_media(version),raw)
