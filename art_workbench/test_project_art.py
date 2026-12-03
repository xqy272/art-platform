"""Check project art contracts independently of the browser and paid hosts."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from .connections import Connections
from .errors import WorkbenchError
from .lifecycle import Lifecycle
from .pipeline_common import png
from .production import Production
from .project_art import add_annotation, handoff_for, prepare_action, prepare_handoff, submit_handoff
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
