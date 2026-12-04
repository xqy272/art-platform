"""Application shell and cross-page navigation for the desktop workbench."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QInputDialog, QMainWindow, QMenu,
                               QMessageBox, QSizePolicy, QWidget)

from .client import Images, Jobs
from .conversation import Conversation
from .delivery import GameDelivery
from .library import Library
from .pages import Overview, Projects, PURPOSES, References, Settings, page_heading
from .review import Review
from .ui import DARK, LIGHT, apply_theme, button, clear, column, icon, preferred, row, scroll, text, version_name
from .work import MethodDialog, PipelinePage, WorkPage

MODULES = [('projects', '项目', 'folder'), ('chat', '对话', 'chat'), ('library', '作品', 'images'), ('reference', '参考', 'book'),
           ('pipeline', '美术管线', 'pipeline'), ('work', '制作', 'work'), ('settings', '设置', 'settings')]
TITLES = {'projects': '项目', 'home': '概况', 'chat': '对话', 'library': '作品', 'reference': '参考', 'pipeline': '美术管线',
          'work': '制作', 'settings': '设置', 'review': '审阅', 'delivery': '交付记录'}


class Window(QMainWindow):
    def __init__(self, root, service):
        super().__init__()
        self.service, self.root = service, root
        self.setWindowTitle('美术工作台')
        self.setMinimumSize(1024, 660)
        self.resize(1360, 870)
        self.settings = QSettings(str(root / 'desktop-ui.ini'), QSettings.Format.IniFormat)
        self.dark = self.settings.value('appearance/dark', False, bool)
        self.side_visible = self.settings.value('appearance/sidebar', True, bool)
        self.theme = DARK if self.dark else LIGHT
        self.client = None
        self.projects = []
        self.project_id = None
        self.snapshot, self.art = {}, {}
        self.page = None
        self.history = []
        self.view, self.args = 'projects', {}
        self.load_serial = 0
        self.jobs = Jobs(self)
        apply_theme(QApplication.instance(), self.theme)
        self.setWindowIcon(icon('brand', '#60646C', 24))
        self.setObjectName('desktop-workbench')
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().setFixedHeight(23)
        shell = QWidget()
        shell.setObjectName('shell')
        stack = column(shell, gap=0)
        self.top_bar = QWidget()
        self.top_bar.setFixedHeight(40)
        self.menus = row(self.top_bar, gap=2, margins=(5, 0, 11, 0))
        stack.addWidget(self.top_bar)
        self.build_menu()
        workbench = QWidget()
        outer = row(workbench, gap=0, margins=(0, 0, 7, 4))
        stack.addWidget(workbench, 1)
        rail = QWidget()
        rail.setFixedWidth(48)
        self.rail = column(rail, gap=4, margins=(5, 4, 5, 4))
        outer.addWidget(rail)
        self.frame = QFrame()
        self.frame.setObjectName('workspace')
        frame = row(self.frame, gap=0, margins=(1, 1, 1, 1))
        outer.addWidget(self.frame, 1)
        self.sidebar_host = QWidget()
        self.sidebar_host.setFixedWidth(190)
        self.sidebar = column(self.sidebar_host, gap=0)
        frame.addWidget(self.sidebar_host)
        main = QWidget()
        main_column = column(main, gap=0)
        self.header_host = QWidget()
        self.header_host.setFixedHeight(47)
        self.header_host.setObjectName('pageHeader')
        self.header = row(self.header_host, margins=(13, 0, 12, 0), gap=5)
        main_column.addWidget(self.header_host)
        self.body_host = QWidget()
        self.body = column(self.body_host, gap=0)
        main_column.addWidget(self.body_host, 1)
        frame.addWidget(main, 1)
        self.setCentralWidget(shell)
        self.shortcuts = [QShortcut(QKeySequence('Ctrl+K'), self), QShortcut(QKeySequence('Alt+Left'), self),
                          QShortcut(QKeySequence('Ctrl+I'), self), QShortcut(QKeySequence('Ctrl+N'), self)]
        for shortcut, command in zip(self.shortcuts, (self.find, self.back, self.import_material, self.new_project)):
            shortcut.activated.connect(command)
        self.render_header()
        self.notice('正在打开本地工作区…', 0)
        self.connect()

    @property
    def project_title(self):
        return self.snapshot.get('project', {}).get('title') or next((p['title'] for p in self.projects if p['id'] == self.project_id), '')

    def project_path(self, suffix):
        return f'/projects/{self.project_id}' + suffix

    def brand(self):
        brand = button('', self.show_projects, variant='icon', symbol='brand', tip='打开项目目录')
        brand.setFixedWidth(39)
        return brand

    def build_menu(self):
        clear(self.menus)
        self.menus.addWidget(self.brand())
        for label, commands in [
            ('文件', [('新建项目', self.new_project), ('导入项目包', self.import_project), ('导入素材', self.import_material), ('退出', self.close)]),
            ('编辑', [('搜索当前工作区', self.find), ('复制工作区路径', lambda: self.copy(str(self.root)))]),
            ('视图', [('返回', self.back), ('显示或收起侧栏', self.toggle_side), ('切换浅色／深色', self.toggle_theme), ('全部项目', self.show_projects)]),
            ('帮助', [('打开离线样例', self.open_sample), ('工具与集成', lambda: self.go('settings', section='tools')), ('打开数据目录', self.open_data_dir)]),
        ]:
            trigger = button(label, variant='ghost', name='application-menu-' + label)
            group = QMenu(trigger)
            for title, call in commands:
                group.addAction(title, call)
            trigger.setMenu(group)
            self.menus.addWidget(trigger)
        self.menus.addStretch()

    def job(self, job, done, owner=None, *, failed=None):
        self.jobs.submit(job, done, failed or (lambda error: self.notice(str(error))), owner=owner or self)

    def notice(self, value, duration=6500):
        self.statusBar().showMessage(str(value), duration)

    def connect(self):
        def load():
            client = self.service.connect()
            return client, client.read('/projects?covers=1')
        def ready(result):
            self.client, self.projects = result
            self.images = Images(self.client, self.jobs)
            self.notice('本地工作区', 4500)
            last_project = self.settings.value('position/project', '', str)
            if any(item['id'] == last_project and not item.get('archived') for item in self.projects):
                self.open_project(last_project, self.settings.value('position/view', 'home', str), history=False)
            else:
                self.go('projects', history=False)
        def failed(error):
            self.notice(error, 0)
            message = QWidget()
            layout = column(message, margins=(24, 20, 24, 20))
            layout.addWidget(text('工作区未打开', weight='title'))
            layout.addWidget(text(error, tone='error', wrap=True))
            layout.addWidget(button('重新连接', self.connect, variant='outline'))
            layout.addStretch()
            clear(self.body)
            self.body.addWidget(message)
        self.job(load, ready, failed=failed)

    def show_projects(self):
        if not self.client:
            return
        self.job(lambda: self.client.read('/projects?covers=1'), self.projects_loaded)

    def projects_loaded(self, projects):
        self.projects = projects
        self.go('projects')

    def open_project(self, project, view='home', history=True, **options):
        if not self.client:
            return
        self.load_serial += 1
        serial = self.load_serial
        self.notice('正在读取项目…', 0)

        def fetch():
            return self.client.read(f'/projects/{project}/workbench'), self.client.read(f'/projects/{project}/art')

        def opened(data):
            if serial != self.load_serial:
                return
            if self.project_id != project and history:
                self.remember()
            self.snapshot, self.art = data
            self.project_id = project
            self.settings.setValue('position/project', project)
            self.notice('项目已打开')
            target = view if view in TITLES and (view != 'review' or options.get('version_id')) else 'home'
            self.go(target, history=False, **options)

        self.job(fetch, opened)

    def reload(self, after=None, owner=None, failed=None):
        project = self.project_id
        if not project:
            return
        def fetch():
            return self.client.read(f'/projects/{project}/workbench'), self.client.read(f'/projects/{project}/art')
        def loaded(data):
            if self.project_id == project and not (self.snapshot.get('cursor', {}).get('store_epoch') == data[0]['cursor'].get('store_epoch')
                                                   and self.snapshot.get('cursor', {}).get('seq', -1) > data[0]['cursor'].get('seq', 0)):
                self.snapshot, self.art = data
            if after and self.project_id == project:
                after()
        self.job(fetch, loaded, owner, failed=failed)

    def remember(self):
        projection = self.args.copy()
        if self.view == 'chat' and isinstance(self.page, Conversation) and self.page.conversation_id:
            projection['conversation_id'] = self.page.conversation_id
        if self.view == 'library' and isinstance(self.page, Library) and self.page.asset_id:
            projection['asset_id'] = self.page.asset_id
        if self.view == 'settings' and isinstance(self.page, Settings):
            projection['section'] = self.page.section
        self.history.append((self.project_id, self.view, projection))
        self.history = self.history[-60:]

    def go(self, view, history=True, **options):
        if not self.client or (not self.project_id and view not in ('settings', 'projects')):
            return
        if history and (self.view != view or self.args != options):
            self.remember()
        self.render_page(view, options)

    def render_page(self, view, options):
        old = self.page
        if old:
            old.hide()
        clear(self.body)
        clear(self.sidebar)
        self.view, self.args = view, dict(options)
        pages = {'projects': Projects, 'home': Overview, 'library': Library, 'chat': Conversation,
                 'reference': References, 'work': WorkPage, 'pipeline': PipelinePage, 'settings': Settings}
        if view == 'review':
            found = self.find_version(options.get('version_id'))
            self.page = Review(self, *found, options.get('baseline')) if found else Library(self)
        elif view == 'delivery':
            self.page = self.delivery_page()
        else:
            self.page = pages[view](self, **options)
        self.body.addWidget(self.page)
        if self.view not in ('projects', 'settings', 'review', 'delivery'):
            self.settings.setValue('position/view', self.view)
        side = getattr(self.page, 'sidebar', None) or self.default_sidebar()
        self.sidebar.addWidget(side)
        self.sidebar_host.setVisible(self.side_visible and self.view != 'review')
        self.render_rail()
        self.render_header()

    def render_rail(self):
        clear(self.rail)
        selected = 'library' if self.view == 'review' else 'projects' if self.view == 'home' else 'work' if self.view == 'delivery' else self.view
        for key, label, picture in MODULES:
            if key == 'settings':
                self.rail.addStretch()
            item = button('', self.show_projects if key == 'projects' else lambda key=key: self.go(key),
                          variant='icon', symbol=picture, tip=label, name='module-' + key)
            item.setCheckable(True)
            item.setChecked(key == selected)
            item.setEnabled(key in ('projects', 'settings') or bool(self.project_id))
            self.rail.addWidget(item, 0, Qt.AlignmentFlag.AlignHCenter)

    def default_sidebar(self):
        side = QWidget()
        side.setObjectName('sidebar')
        layout = column(side, gap=3, margins=(9, 10, 9, 10))
        if self.view == 'library' and isinstance(self.page, Library):
            layout.addWidget(text('作品库', weight='section'))
            choices = self.page.category
            for index in range(choices.count()):
                item = button(choices.itemText(index), lambda i=index: choices.setCurrentIndex(i), variant='nav',
                              symbol='images' if index == 0 else 'layers')
                item.setCheckable(True)
                item.setChecked(choices.currentIndex() == index)
                choices.currentIndexChanged.connect(lambda selected, i=index, item=item: item.setChecked(selected == i))
                layout.addWidget(item)
        elif self.view in ('work', 'delivery'):
            layout.addWidget(text('制作与交付', weight='section'))
            for view in ('work', 'delivery'):
                entry = button(TITLES[view], lambda view=view: self.go(view), variant='nav', symbol='work' if view == 'work' else 'download')
                entry.setCheckable(True)
                entry.setChecked(self.view == view)
                layout.addWidget(entry)
        else:
            top = row()
            top.addWidget(text('项目', weight='section'), 1)
            top.addWidget(button('', self.new_project, variant='icon', symbol='plus', tip='新建项目'))
            layout.addLayout(top)
            layout.addWidget(button('所有项目', self.show_projects, variant='nav', symbol='folder'))
            for project in self.projects:
                if project.get('archived') and project['id'] != self.project_id:
                    continue
                title = project['title']
                entry = button(title if len(title) <= 13 else title[:12] + '…', lambda p=project: self.open_project(p['id']), variant='nav', tip=title)
                entry.setCheckable(True)
                entry.setChecked(project['id'] == self.project_id and self.view != 'projects')
                layout.addWidget(entry)
        layout.addStretch()
        return side

    def render_header(self):
        clear(self.header)
        if self.view == 'review':
            self.header.addWidget(button('返回', self.back, symbol='back'))
        else:
            self.header.addWidget(button('', self.toggle_side, variant='icon', symbol='left', tip='左侧栏'))
        if self.project_id and self.view != 'projects':
            short = self.project_title
            chooser = button((short[:24] + '…' if len(short) > 25 else short) + '  ▾', self.project_menu, symbol='folder', tip=short)
            self.header.addWidget(chooser)
            self.project_anchor = chooser
            self.header.addWidget(text('›', tone='muted'))
        self.crumb = button(TITLES[self.view])
        self.crumb.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.header.addWidget(self.crumb)
        self.header.addStretch()
        self.header.addWidget(button('', self.find, variant='icon', symbol='search', tip='搜索（Ctrl+K）'))
        self.header.addWidget(button('', self.toggle_theme, variant='icon', symbol='sun' if self.dark else 'moon', tip='切换浅色' if self.dark else '切换深色', name='theme-toggle'))
        if self.view == 'chat':
            self.header.addWidget(button('', self.page.toggle_inspector, variant='icon', symbol='right', tip='本次制作与版本'))

    def set_page_subtitle(self, title, menu=None):
        short = title if len(title) <= 33 else title[:32] + '…'
        self.crumb.setText(short + ('  ▾' if menu else ''))
        self.crumb.setToolTip(title)
        if menu and self.crumb.property('submenu') is None:
            self.crumb.clicked.connect(lambda: menu(self.crumb))
            self.crumb.setProperty('submenu', True)

    def project_menu(self):
        menu = QMenu(self)
        menu.addAction('项目概况', lambda: self.go('home'))
        menu.addAction('所有项目', self.show_projects)
        menu.addSeparator()
        for project in self.projects:
            if not project.get('archived'):
                menu.addAction(project['title'], lambda project=project: self.open_project(project['id'], self.view))
        menu.exec(self.project_anchor.mapToGlobal(self.project_anchor.rect().bottomLeft()))

    def back(self):
        if not self.history:
            self.go('library' if self.view == 'review' else 'projects', history=False)
            return
        project, view, options = self.history.pop()
        if project and project != self.project_id:
            self.open_project(project, view, history=False, **options)
        else:
            self.go(view, history=False, **options)

    def find(self):
        if self.view == 'projects' and isinstance(self.page, Projects):
            self.page.filter.setFocus()
        elif self.view == 'chat' and isinstance(self.page, Conversation):
            self.page.search.setFocus()
        elif self.view == 'pipeline' and isinstance(self.page, PipelinePage):
            self.page.search.setFocus()
        elif self.project_id:
            self.go('library')
            self.page.filter.setFocus()

    def new_project(self):
        if not self.client:
            return
        title, ok = QInputDialog.getText(self, '新建项目', '项目名称')
        if ok and title.strip():
            self.job(lambda: self.client.write('/projects', {'title': title.strip()}), lambda result: self.after_project(result['id']))

    def after_project(self, project, **options):
        def ready(projects):
            self.projects = projects
            self.open_project(project, **options)
        self.job(lambda: self.client.read('/projects?covers=1'), ready)

    def open_sample(self):
        if self.client:
            self.job(lambda: self.client.write('/open-sample'), lambda sample: self.after_project(sample['project_id'], sample=sample['version_id']))

    def import_project(self):
        if not self.client:
            return
        path, _ = QFileDialog.getOpenFileName(self, '导入项目包', '', '工作台项目包 (*.zip)')
        if path:
            self.job(lambda: self.client.preview_package(path), lambda data: self.accept_package(data, path))

    def accept_package(self, package, path):
        preview = package['preview']
        if preview['kind'] != 'art-project':
            self.notice('请选择工作台项目包。')
            return
        project_title = (preview.get('project') or {}).get('title') or Path(path).stem
        message = f'导入「{project_title}」及其 {preview.get("files", 0)} 个文件？'
        if QMessageBox.question(self, '确认导入项目包', message) == QMessageBox.StandardButton.Yes:
            self.job(lambda: self.client.write('/maintenance/import-project', {'package_id': package['package_id']}),
                     lambda result: self.after_project(result['project_id']))

    def import_material(self):
        if not self.project_id:
            self.notice('请先打开项目。')
            return
        if self.view != 'library':
            self.go('library')
        self.page.import_media()

    def find_version(self, version_id):
        return next(((asset, version) for asset in self.snapshot.get('assets', []) if not asset.get('trashed')
                     for version in asset['versions'] if version['id'] == version_id), None)

    def review(self, asset_id, version_id=None, baseline=None, history=True):
        asset = next((item for item in self.snapshot.get('assets', []) if item['id'] == asset_id and item.get('versions')), None)
        if not asset:
            self.notice('当前项目找不到该作品。')
            return
        version = version_id or preferred(asset)['id']
        self.go('review', history=history, version_id=version, baseline=baseline)

    def pick_version(self, title):
        versions = {f'{asset["name"]}  ·  {version_name(asset, version)}  [{version["id"][-6:]}]': version
                    for asset in self.snapshot.get('assets', []) if not asset.get('trashed') for version in asset['versions']}
        if not versions:
            self.notice('当前项目还没有作品。')
            return None
        value, ok = QInputDialog.getItem(self, title, '素材版本', list(versions), 0, False)
        return versions.get(value) if ok else None

    def add_reference(self, version=None):
        version = version or self.pick_version('选择参考版本')
        if not version:
            return
        label, ok = QInputDialog.getItem(self, '登记参考', '用途', list(PURPOSES.values()), 0, False)
        if ok:
            purpose = next(key for key, value in PURPOSES.items() if value == label)
            self.job(lambda: self.client.write(self.project_path('/references'), {'version_id': version['id'], 'purpose': purpose}),
                     lambda _: self.go('reference', history=False) if self.view == 'reference' else self.notice('已添加固定版本参考'))

    def method(self, version=None, method_id=None, region=None):
        if not self.project_id:
            return
        if version and not method_id:
            data = version.get('manifest') or {}
            method_id = 'local.refine@1' if data.get('frames') else 'local.crop@1'
        self.job(lambda: self.client.read(self.project_path('/methods')), lambda result: self.prepare_method(result['methods'], version, method_id, region))

    def prepare_method(self, methods, version, method_id, region):
        dialog = MethodDialog(self, methods, method_id, version, region)
        if dialog.exec():
            self.job(lambda: self.client.write('/work-orders', dialog.payload),
                     lambda result: self.reload(lambda: self.go('work', work=result['id'])))

    def handoff(self, version, annotations):
        goal, ok = QInputDialog.getMultiLineText(self, '准备工作说明', '处理要求')
        if ok and goal.strip():
            body = {'version_id': version['id'], 'annotation_ids': annotations, 'goal': goal, 'method': 'local.refine@1'}
            def prepared(record):
                self.copy(record['id'])
                self.notice('工作说明已准备，编号已复制。')
            self.job(lambda: self.client.write(self.project_path('/handoffs'), body), prepared)

    def delivery_page(self):
        content = QWidget()
        layout = column(content, margins=(24, 16, 24, 16))
        layout.addLayout(page_heading('交付记录'))
        records = self.snapshot.get('deliveries', [])
        if not records:
            layout.addWidget(text('还没有交付包。', tone='muted'))
        elif self.art.get('location', {}).get('game_root'):
            layout.addWidget(button('交付到游戏工程', lambda: GameDelivery(self).exec(), variant='outline', name='install-delivery'))
        else:
            layout.addWidget(button('关联游戏工程', lambda: self.go('home'), symbol='folder'))
        for delivery in records:
            line = row()
            pair = self.find_version(delivery['version_id'])
            line.addWidget(text(version_name(*pair) if pair else delivery['version_id'], weight='section'), 1)
            line.addWidget(text(delivery['created_at'][:10], tone='muted'))
            line.addWidget(button('下载 ZIP', lambda value=delivery: self.save_download(value['download_url'], '美术交付.zip'), symbol='download'))
            layout.addLayout(line)
        layout.addStretch()
        return scroll(content)

    def save_download(self, url, name):
        destination, _ = QFileDialog.getSaveFileName(self, '保存到本机', name)
        if destination:
            self.job(lambda: self.client.download(url, destination), lambda path: self.notice(f'已保存 {path.name}'))

    def toggle_theme(self):
        if not self.client:
            return
        self.dark = not self.dark
        self.theme = DARK if self.dark else LIGHT
        self.settings.setValue('appearance/dark', self.dark)
        apply_theme(QApplication.instance(), self.theme)
        self.build_menu()
        options = self.args.copy()
        if self.view == 'settings' and isinstance(self.page, Settings):
            options['section'] = self.page.section
        if self.view == 'chat' and isinstance(self.page, Conversation):
            options['conversation_id'] = self.page.conversation_id
        if self.view == 'library' and isinstance(self.page, Library):
            options['asset_id'] = self.page.asset_id
        self.go(self.view, history=False, **options)

    def toggle_side(self):
        if not self.client:
            return
        self.side_visible = not self.side_visible
        self.settings.setValue('appearance/sidebar', self.side_visible)
        self.sidebar_host.setVisible(self.side_visible and self.view != 'review')

    def copy(self, value):
        if value:
            QApplication.clipboard().setText(value)

    def open_data_dir(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.root)))

    def closeEvent(self, event):
        self.settings.sync()
        self.jobs.close()
        super().closeEvent(event)
