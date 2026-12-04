"""Exercise the native window against the real local service."""
from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton, QSpinBox
    from .client import LocalService
    from .library import ID, Library
    from .review import Review
    from .work import MethodDialog
    from .window import Window
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, 'Install art_workbench/desktop/requirements.txt to exercise Qt.')
class DesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        platform = os.environ.get('QT_QPA_PLATFORM', 'offscreen')
        with patch.dict(os.environ, {'QT_QPA_PLATFORM': platform}):
            cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.folder = TemporaryDirectory(prefix='art-desktop-test-')
        self.root = Path(self.folder.name).resolve()
        self.service = LocalService(self.root, 0)
        self.window = Window(self.root, self.service)
        self.addCleanup(self.cleanup)
        self.window.resize(1280, 850)
        self.window.show()
        self.wait(lambda: self.window.client and self.window.page, 'native project directory')

    def cleanup(self):
        self.window.close()
        self.service.close()
        self.folder.cleanup()

    def wait(self, test, label, seconds=12):
        until = monotonic() + seconds
        while monotonic() < until:
            result = test()
            if result:
                return result
            self.app.processEvents()
            sleep(.018)
        self.fail('Timed out: ' + label + ' · ' + self.window.statusBar().currentMessage())

    def click(self, name):
        control = self.wait(lambda: next((w for w in self.window.findChildren(QPushButton, name)
                                         if w.isVisible() and w.isEnabled()), None), name)
        QTest.mouseClick(control, Qt.MouseButton.LeftButton)

    def test_default_native_sample_to_frame_review_and_adoption(self):
        self.click('open-sample')
        self.wait(lambda: self.window.view == 'home', 'sample overview')
        project = self.window.project_id
        self.click('module-library')
        self.wait(lambda: isinstance(self.window.page, Library) and self.window.page.gallery.count() == 4, 'gallery')
        library = self.window.page
        item = next(library.gallery.item(i) for i in range(library.gallery.count()) if '精灵表' in library.gallery.item(i).text())
        asset_id = item.data(ID)
        library.gallery.setCurrentItem(item)
        library.set_layout(True)
        self.click('library-review')
        review = self.wait(lambda: self.window.page if isinstance(self.window.page, Review) else None, 'review')
        self.wait(lambda: all(not pane.canvas.image.isNull() for pane in review.panes), 'review media')
        self.assertEqual(len(review.panes), 2)
        self.assertGreaterEqual(min(pane.canvas.width() for pane in review.panes), 320)
        candidate = review.panes[-1]
        candidate.film.setCurrentRow(2)
        self.assertEqual(candidate.index, 2)
        self.assertIn('3 / 4 帧', candidate.position.text())
        review.background.setCurrentIndex(review.background.findData('checker'))
        self.click('theme-toggle')
        self.wait(lambda: self.window.page is not review and isinstance(self.window.page, Review), 'dark review')
        review = self.window.page
        self.assertTrue(self.window.dark)
        self.assertEqual(review.background.currentData(), 'checker')
        self.assertEqual(review.panes[-1].index, 2)
        adopted = review.version['id']
        self.click('adopt-version')
        self.wait(lambda: next(a for a in self.window.snapshot['assets'] if a['id'] == asset_id)['adoption']['version_id'] == adopted, 'adoption')
        response = self.window.client.write('/deliveries', {'project_id': project, 'version_id': adopted})
        zip_path = self.root / 'desktop-test-delivery.zip'
        self.window.client.download(response['download_url'], zip_path)
        self.assertEqual(sha256(zip_path.read_bytes()).hexdigest(), response['sha256'])
        self.window.back()
        self.assertEqual(self.window.view, 'library')
        self.assertEqual(self.window.page.asset_id, asset_id)

    def test_conversation_retains_unsent_draft(self):
        self.click('open-sample')
        self.wait(lambda: self.window.view == 'home', 'sample overview')
        project = self.window.project_id
        conversation = self.window.client.write(f'/projects/{project}/conversations', {'title': '动画审阅讨论'})
        self.window.go('chat', conversation_id=conversation['id'])
        self.wait(lambda: self.window.page.state, 'conversation loaded')
        self.window.page.input.setPlainText('检查第 3 帧的留边')
        self.window.go('library')
        self.window.back()
        self.wait(lambda: self.window.page.state, 'conversation restored')
        self.assertEqual(self.window.page.input.toPlainText(), '检查第 3 帧的留边')
        self.assertTrue(self.window.page.inspector.isVisible())

    def test_split_and_retime_through_native_method_forms(self):
        self.click('open-sample')
        self.wait(lambda: self.window.view == 'home', 'sample overview')
        project = self.window.project_id
        client = self.window.client
        asset = next(asset for asset in self.window.snapshot['assets'] if '精灵表' in asset['name'])
        methods = client.read(f'/projects/{project}/methods')['methods']
        split = MethodDialog(self.window, methods, 'sequence.sheet@1', asset['versions'][0])
        split.submit()
        self.assertEqual(split.payload['params']['count'], 4)
        split_work = client.write('/work-orders', split.payload)
        result = self.wait(lambda: self.ready(split_work['id']), 'offline sprite sheet processing')
        self.window.reload()
        pair = self.wait(lambda: self.window.find_version(result['version_id']), 'published animation')
        animation = pair[1]
        self.assertEqual(len(animation['manifest']['frames']), 4)
        adjust = MethodDialog(self.window, methods, 'local.refine@1', animation)
        adjust.findChild(QSpinBox, 'param-duration_ms').setValue(150)
        adjust.submit()
        changed = client.write('/work-orders', adjust.payload)
        revised = self.wait(lambda: self.ready(changed['id']), 'retiming')
        self.window.reload()
        output = self.wait(lambda: self.window.find_version(revised['version_id']), 'published retimed animation')[1]
        self.assertEqual(sum(frame['duration_ms'] for frame in output['manifest']['frames']), 600)
        self.assertEqual([frame['sha256'] for frame in output['manifest']['frames']],
                         [frame['sha256'] for frame in animation['manifest']['frames']])

    def ready(self, work):
        response = self.window.client.read('/work-orders/' + work)
        self.assertNotEqual(response['state'], 'failed', str(response.get('error')))
        return response if response['state'] == 'ready' else None
