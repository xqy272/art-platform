"""Project directory, overview, reference board and settings for the desktop client."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QInputDialog,
                               QLineEdit, QMessageBox, QPlainTextEdit, QSpinBox, QWidget)

from ..connections import PROTOCOLS
from .ui import ArtPreview, button, clear, column, divider, display_title, preferred, row, scroll, search, text


def page_heading(title, *buttons):
    layout = row()
    layout.addWidget(text(title, weight='title', wrap=True), 1)
    for entry in buttons:
        layout.addWidget(entry)
    return layout


class Projects(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        layout = column(self, margins=(27, 20, 27, 17), gap=11)
        layout.addLayout(page_heading('项目', button('导入项目包', window.import_project, variant='outline', symbol='upload'),
                                     button('新建项目', window.new_project, variant='primary', symbol='plus', name='new-project')))
        tools = row()
        self.select = QComboBox()
        self.select.addItem('活跃项目', False)
        self.select.addItem('已归档', True)
        self.select.currentIndexChanged.connect(self.draw)
        tools.addWidget(self.select)
        tools.addStretch()
        self.filter = search('搜索项目')
        self.filter.setMaximumWidth(290)
        self.filter.textChanged.connect(self.draw)
        tools.addWidget(self.filter)
        layout.addLayout(tools)
        layout.addWidget(divider())
        content = QWidget()
        self.items = column(content, margins=(0, 0, 7, 0), gap=8)
        layout.addWidget(scroll(content), 1)
        self.draw()

    def draw(self):
        clear(self.items)
        active = [project for project in self.window.projects if bool(project.get('archived')) == self.select.currentData()
                  and self.filter.text().casefold() in project['title'].casefold()]
        for project in active:
            box = QWidget()
            box.setObjectName('outlined')
            strip = row(box, gap=12, margins=(8, 6, 9, 6))
            art = ArtPreview(self.window, project.get('cover_url'), inset=4)
            art.setFixedSize(94, 62)
            strip.addWidget(art)
            heading = column(gap=2)
            heading.addWidget(text(project['title'], weight='section', wrap=True))
            heading.addWidget(text(f'{project.get("asset_count", 0)} 件作品  ·  {project["created_at"][:10]}', tone='muted', weight='small'))
            strip.addLayout(heading, 1)
            strip.addWidget(button('打开项目', lambda project=project: self.window.open_project(project['id']), symbol='forward'))
            self.items.addWidget(box)
        if not active:
            self.items.addWidget(text('没有匹配的项目' if self.filter.text() else '没有归档项目' if self.select.currentData() else '还没有项目', tone='muted'))
        self.items.addSpacing(12)
        self.items.addWidget(divider())
        sample = row()
        summary = column(gap=3)
        summary.addWidget(text('Moss Signal', weight='section'))
        summary.addWidget(text('离线样例 · 浏览、拆帧、调整时序和导出', tone='muted', weight='small'))
        sample.addLayout(summary, 1)
        sample.addWidget(button('打开离线样例', self.window.open_sample, symbol='forward', variant='outline', name='open-sample'))
        self.items.addLayout(sample)
        self.items.addStretch()


class Overview(QWidget):
    def __init__(self, window, sample=None):
        super().__init__()
        self.window = window
        self.project = window.project_id
        self.info = window.art
        content = QWidget()
        layout = column(content, margins=(24, 16, 24, 16), gap=12)
        layout.addLayout(page_heading(window.project_title, button('查看作品', lambda: window.go('library'), symbol='images', variant='outline'),
                                     button('项目约定', self.spec, symbol='book', variant='outline')))
        if sample:
            pair = window.find_version(sample)
            if pair:
                layout.addWidget(button('拆分样例精灵表', lambda: window.method(version=pair[1], method_id='sequence.sheet@1'), symbol='pipeline', variant='primary'))
        layout.addWidget(divider())
        recent = row(gap=12)
        all_assets = [asset for asset in window.snapshot['assets'] if asset.get('versions') and not asset.get('trashed')]
        for asset in list(reversed(all_assets))[:3]:
            version = preferred(asset)
            box = QWidget()
            card = column(box, gap=4)
            preview = ArtPreview(window, window.images.preview(version, 420))
            preview.setFixedHeight(128)
            card.addWidget(preview)
            card.addWidget(button(display_title(asset), lambda asset=asset, version=version: window.review(asset['id'], version['id']), variant='nav'))
            recent.addWidget(box, 1)
        if all_assets:
            layout.addWidget(text('最近作品', weight='section'))
            layout.addLayout(recent)
        else:
            layout.addLayout(page_heading('素材', button('导入素材', self.go_import, symbol='upload', variant='outline')))
        layout.addWidget(divider())
        inventory = row()
        inventory.addWidget(text('素材清单', weight='section'), 1)
        inventory.addWidget(button('添加待做素材', self.add_material, symbol='plus'))
        layout.addLayout(inventory)
        for item in self.info.get('items', []):
            entry = row()
            entry.addWidget(text(item['title'], wrap=True), 1)
            for key, label in [('in_game_version_id', '游戏使用'), ('exported_version_id', '已导出'), ('adopted_version_id', '已采用'), ('candidate_version_id', '待审候选')]:
                if item.get(key) and (pair := window.find_version(item[key])):
                    entry.addWidget(button(label, lambda pair=pair: window.review(pair[0]['id'], pair[1]['id'])))
            entry.addWidget(button('关联作品', lambda item=item: self.associate(item)))
            layout.addLayout(entry)
        if not self.info.get('items'):
            layout.addWidget(text('还没有待做素材。', tone='muted'))
        layout.addWidget(divider())
        system = row()
        system.addWidget(text('工程与宿主', weight='section'), 1)
        system.addWidget(button('配置绑定', self.bind, symbol='settings'))
        layout.addLayout(system)
        location = self.info.get('location', {})
        host = {'codex': 'Codex', 'claude': 'Claude Code'}.get(location.get('host'), '宿主未绑定')
        layout.addWidget(text(f'{host}  ·  {location.get("game_root") or "工程未绑定"}', tone='muted', wrap=True))
        character = row()
        character.addWidget(text('角色', weight='section'), 1)
        character.addWidget(button('添加角色', self.character, symbol='plus'))
        layout.addLayout(character)
        for item in self.info.get('characters', []):
            layout.addWidget(text(item['name']))
        layout.addStretch()
        column(self, gap=0).addWidget(scroll(content))

    def update(self, suffix, body):
        self.window.job(lambda: self.window.client.write(f'/projects/{self.project}' + suffix, body),
                        lambda _: self.window.reload(lambda: self.window.go('home', history=False)), self)

    def go_import(self):
        self.window.go('library')
        self.window.page.import_media()

    def spec(self):
        spec = self.info['spec']
        draft = self.window.settings.value(f'projects/{self.project}/spec-draft', spec['text'], str)
        value, ok = QInputDialog.getMultiLineText(self, '项目约定', f'DESIGN.md · 当前修订 {spec["rev"]}', draft)
        if ok:
            self.window.settings.setValue(f'projects/{self.project}/spec-draft', value)
            self.update('/spec', {'text': value, 'expected_rev': spec['rev']})

    def add_material(self):
        name, ok = QInputDialog.getText(self, '新增待做素材', '素材名称')
        if not ok or not name.strip():
            return
        categories = self.info['categories']
        chosen, valid = QInputDialog.getItem(self, '新增待做素材', '素材类别', list(categories.values()), 0, False)
        if valid:
            self.update('/materials', {'title': name.strip(), 'category': next(key for key in categories if categories[key] == chosen)})

    def associate(self, material):
        version = self.window.pick_version('关联作品的确切版本')
        if version:
            body = {'asset_id': version['asset_id']}
            if QMessageBox.question(self, '登记游戏使用版', '同时把这一版登记为游戏在用版？') == QMessageBox.StandardButton.Yes:
                body['in_game_version_id'] = version['id']
            self.update('/materials/' + material['id'], body)

    def bind(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('工程与宿主')
        form = QFormLayout(dialog)
        location = self.info['location']
        root = QLineEdit(location.get('game_root') or '')
        host = QComboBox()
        host.addItem('未绑定', None)
        for item in self.info['hosts']:
            host.addItem(item['name'], item['id'])
        host.setCurrentIndex(max(0, host.findData(location.get('host'))))
        form.addRow('游戏工程路径', root)
        form.addRow('', button('选择目录', lambda: self.pick_root(root)))
        form.addRow('外部宿主', host)
        form.addRow(button('保存绑定', dialog.accept, variant='primary'))
        dialog.resize(460, 170)
        if dialog.exec():
            self.update('/location', {'host': host.currentData(), 'game_root': root.text().strip() or None})

    def pick_root(self, target):
        if choice := QFileDialog.getExistingDirectory(self, '选择游戏工程', target.text()):
            target.setText(choice)

    def character(self):
        name, ok = QInputDialog.getText(self, '新增角色', '角色名称')
        if ok and name.strip():
            self.update('/characters', {'name': name.strip()})


PURPOSES = {'identity': '身份', 'style': '风格', 'pose': '姿势', 'composition': '构图', 'material': '材质',
            'structure': '结构', 'rhythm': '节奏', 'base': '修改起点', 'reference': '参考'}


class References(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window, self.data = window, []
        layout = column(self, margins=(24, 16, 24, 15), gap=9)
        layout.addLayout(page_heading('参考', button('添加固定版本', window.add_reference, symbol='plus', variant='primary')))
        self.filter = QComboBox()
        self.filter.addItem('所有用途', None)
        for rule, name in PURPOSES.items():
            self.filter.addItem(name, rule)
        self.filter.setMaximumWidth(200)
        self.filter.currentIndexChanged.connect(self.render)
        layout.addWidget(self.filter)
        content = QWidget()
        self.board = column(content, margins=(0, 3, 5, 4), gap=11)
        layout.addWidget(scroll(content), 1)
        window.job(lambda: window.client.read(window.project_path('/references')), self.load, self)

    def load(self, data):
        self.data = data.get('references', [])
        self.render()

    def render(self):
        clear(self.board)
        for item in self.data:
            if self.filter.currentData() and item['purpose'] != self.filter.currentData():
                continue
            card = QWidget()
            card.setObjectName('outlined')
            inner = row(card, margins=(8, 7, 9, 7), gap=11)
            preview = ArtPreview(self.window, item['media_url'] + '?preview=320')
            preview.setFixedSize(156, 112)
            inner.addWidget(preview)
            info = column(gap=3)
            info.addWidget(text(item['asset_name'], weight='section', wrap=True))
            info.addWidget(text(PURPOSES.get(item['purpose'], item['purpose']), tone='muted', weight='small'))
            if item.get('note'):
                info.addWidget(text(item['note'], wrap=True))
            inner.addLayout(info, 1)
            if pair := self.window.find_version(item['version_id']):
                inner.addWidget(button('查看版本', lambda pair=pair: self.window.review(pair[0]['id'], pair[1]['id'])))
                inner.addWidget(button('引用到对话', lambda pair=pair: self.window.go('chat', attach=pair[1]['id']), variant='outline'))
            self.board.addWidget(card)
        if not self.data:
            self.board.addWidget(text('还没有固定参考。', tone='muted'))
        self.board.addStretch()


class Settings(QWidget):
    SECTIONS = [('general', '常规与外观'), ('models', '模型与连接'), ('usage', '使用情况'),
                ('tools', '工具与集成'), ('data', '数据与备份')]

    def __init__(self, window, section=None):
        super().__init__()
        self.window = window
        self.sidebar = QWidget()
        self.sidebar.setObjectName('sidebar')
        side = column(self.sidebar, margins=(10, 13, 10, 10), gap=3)
        side.addWidget(text('设置', weight='section'))
        self.tabs = {}
        for key, title in self.SECTIONS:
            tab = button(title, lambda key=key: self.select(key), variant='nav')
            tab.setCheckable(True)
            self.tabs[key] = tab
            side.addWidget(tab)
        side.addStretch()
        content = QWidget()
        self.rows = column(content, margins=(24, 17, 24, 17), gap=11)
        column(self, gap=0).addWidget(scroll(content), 1)
        self.select(section or 'general')

    def select(self, section):
        self.section = section
        clear(self.rows)
        for page, entry in self.tabs.items():
            entry.setChecked(page == section)
        self.rows.addLayout(page_heading(dict(self.SECTIONS)[section], button('返回工作', self.window.back, symbol='back')))
        self.rows.addWidget(divider())
        if section == 'general':
            self.setting_row('界面主题', '主题应用于窗口、列表和菜单。', button('浅色' if self.window.dark else '深色', self.window.toggle_theme, variant='outline'))
            self.setting_row('左侧栏', '切换当前工作区的项目与分类面板。', button('切换左侧栏', self.window.toggle_side, variant='outline'))
            self.setting_row('键盘操作', 'Ctrl+K 搜索　Alt+← 返回　审阅方向键逐帧　空格播放')
        elif section == 'models':
            self.rows.addWidget(button('添加连接', self.connection, symbol='plus', variant='outline'))
            self.window.job(lambda: self.window.client.read('/connections'), self.show_models, self)
        elif section == 'tools':
            self.window.job(lambda: self.window.client.read('/integrations'), self.show_tools, self)
        elif section == 'usage' and self.window.project_id:
            self.window.job(lambda: self.window.client.read(self.window.project_path('/budget')), self.show_usage, self)
        elif section == 'data':
            self.setting_row('工作区路径', str(self.window.root), button('打开文件夹', self.window.open_data_dir, variant='outline'))
            self.setting_row('工作区备份', '生成包含项目和素材的 ZIP 备份。', button('创建备份', self.backup, variant='outline'))
            self.setting_row('导入项目', '读取工作台项目包，原包保留。', button('选择项目包', self.window.import_project, variant='outline'))
            if self.window.project_id:
                self.setting_row('项目包', '打包当前项目，以便移动到另一工作区。', button('导出当前项目', self.export_project, variant='outline'))
        else:
            self.rows.addWidget(text('请先打开一个项目。', tone='muted'))
        self.rows.addStretch()

    def setting_row(self, title, description, action=None):
        line = row()
        label = column(gap=3)
        label.addWidget(text(title, weight='section'))
        label.addWidget(text(description, tone='muted', wrap=True))
        line.addLayout(label, 1)
        if action:
            line.addWidget(action)
        self.rows.insertLayout(self.rows.count() - 1 if self.rows.count() and self.rows.itemAt(self.rows.count() - 1).spacerItem() else self.rows.count(), line)

    def show_models(self, data):
        if self.section != 'models':
            return
        if not data['connections']:
            self.setting_row('暂无连接', '可在需要时添加图像、视频或对话服务。')
        for connection in data['connections']:
            self.setting_row(connection['name'], '  ·  '.join(filter(None, (connection['model'], connection['status']))),
                             button('编辑', lambda connection=connection: self.connection(connection), variant='outline'))

    def connection(self, current=None):
        value = current or {}
        dialog = QDialog(self)
        dialog.setWindowTitle('编辑连接' if current else '添加连接')
        form = QFormLayout(dialog)
        kind, protocol = QComboBox(), QComboBox()
        for key, label in [('chat', '对话与读图'), ('image', '图像'), ('video', '视频'), ('cli', '本地 CLI')]:
            kind.addItem(label, key)
        kind.setCurrentIndex(max(0, kind.findData(value.get('kind'))))
        def options():
            protocol.clear()
            protocol.addItems(PROTOCOLS[kind.currentData()])
            if value.get('protocol'):
                protocol.setCurrentIndex(max(0, protocol.findText(value['protocol'])))
        kind.currentIndexChanged.connect(options)
        options()
        name = QLineEdit(value.get('name', ''))
        host = QLineEdit(value.get('base_url', ''))
        model = QLineEdit(value.get('model', ''))
        token = QLineEdit()
        token.setEchoMode(QLineEdit.EchoMode.Password)
        token.setPlaceholderText('留空沿用已保存的凭据' if current else '在本机保存凭据')
        default = QCheckBox('用作新制作默认连接')
        default.setChecked(value.get('is_default', False))
        for label, widget in [('用途', kind), ('连接名', name), ('接口地址', host), ('协议', protocol), ('模型', model), ('API 密钥', token)]:
            form.addRow(label, widget)
        form.addRow(default)
        footer = row()
        if current:
            footer.addWidget(button('检查现有连接', lambda: self.check_connection(current)))
        footer.addStretch()
        footer.addWidget(button('保存', dialog.accept, variant='primary'))
        form.addRow(footer)
        dialog.resize(525, 355)
        if dialog.exec():
            body = {'kind': kind.currentData(), 'name': name.text().strip(), 'base_url': host.text().strip(),
                    'protocol': protocol.currentText(), 'model': model.text().strip(), 'is_default': default.isChecked(),
                    'defaults': value.get('defaults', {})}
            if current:
                body.update(id=current['id'], config_version=current['config_version'])
            if token.text():
                body['api_key'] = token.text()
            self.window.job(lambda: self.window.client.write('/connections', body), lambda _: self.select('models'), self)

    def check_connection(self, current):
        self.window.job(lambda: self.window.client.write(f'/connections/{current["id"]}/check'),
                        lambda result: self.window.notice(result.get('message') or result.get('status', '连接检查已完成')), self)

    def show_usage(self, data):
        if self.section == 'usage':
            label = data.get('max_requests')
            self.setting_row('累计请求', f'已完成 {data.get("settled", 0)} · 在途或待核对 {data.get("reserved", 0)} · 上限 ' + (str(label) if label is not None else '未设置'),
                             button('设置限额', lambda: self.budget(label), variant='outline'))

    def budget(self, current):
        value, ok = QInputDialog.getText(self, '请求限额', '填写非负整数，留空为不限额', text=str(current) if current is not None else '')
        if ok and (not value.strip() or value.strip().isdecimal()):
            self.window.job(lambda: self.window.client.write(self.window.project_path('/budget'), {'max_requests': int(value) if value.strip() else None}),
                            lambda _: self.select('usage'), self)

    def show_tools(self, data):
        if self.section == 'tools':
            for host in data.get('hosts', []):
                self.setting_row(host['name'], '本机有可执行文件' if host['installed'] else '未找到本机可执行文件')
            if self.window.project_id:
                self.rows.insertWidget(self.rows.count() - 1, button('查看项目方法', lambda: self.window.go('pipeline'), variant='outline'))

    def backup(self):
        self.window.job(lambda: self.window.client.write('/maintenance/backup'),
                        lambda result: self.window.save_download(result['download_url'], '美术工作台备份.zip'), self)

    def export_project(self):
        self.window.job(lambda: self.window.client.write(self.window.project_path('/portable')),
                        lambda result: self.window.save_download(result['download_url'], self.window.project_title + '.zip'), self)
