"""Native pipe catalog and workflow forms backed by registered method contracts."""
from __future__ import annotations

import json

from PySide6.QtCore import QSize, QTimer, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QInputDialog, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QSpinBox, QWidget)

from .ui import button, clear, column, divider, row, scroll, search, text, version_name

WORK_STATES = {'queued': '等待执行', 'running': '正在执行', 'ready': '已产出', 'failed': '失败', 'paused': '已暂停',
               'stopped': '已停止', 'waiting_approval': '待批准', 'interrupted': '已中断', 'acceptance_unknown': '受理待核对'}
METHOD_GROUPS = (
    ('角色与动作', ('character.', 'sequence.', 'video.', 'provider.', 'rig.', 'source.aseprite')),
    ('地图与场景', ('terrain.', 'background.', 'source.tiled')),
    ('特效', ('vfx.', 'source.effekseer')),
    ('图像与界面', ('local.', 'ui.')),
    ('交付', ('export.',)),
)


class WorkPage(QWidget):
    def __init__(self, window, work=None):
        super().__init__()
        self.window = window
        self.project = window.project_id
        self.focused = work
        layout = column(self, margins=(23, 17, 22, 15), gap=8)
        header = row()
        header.addWidget(text('制作', weight='title'), 1)
        header.addWidget(button('描述一个新动作', self.first_action, symbol='chat', variant='outline'))
        header.addWidget(button('准备新工作', self.window.method, symbol='plus', variant='primary', name='new-work'))
        layout.addLayout(header)
        tools = row()
        self.filter = QComboBox()
        for label, value in [('全部记录', 'all'), ('进行中', 'active'), ('待处理', 'waiting'), ('已完成', 'ready')]:
            self.filter.addItem(label, value)
        self.filter.currentIndexChanged.connect(self.render)
        tools.addWidget(self.filter)
        tools.addStretch()
        tools.addWidget(button('交付记录', lambda: window.go('delivery'), symbol='download'))
        layout.addLayout(tools)
        content = QWidget()
        self.records = column(content, gap=9, margins=(0, 4, 8, 4))
        self.area = scroll(content)
        layout.addWidget(self.area, 1)
        self.timer = QTimer(self, interval=1100)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.busy = False
        self.current = None
        self.render()

    def refresh(self):
        if self.busy or self.project != self.window.project_id:
            return
        self.busy = True
        def arrived():
            self.busy = False
            if self.isVisible() and self.current != self.window.snapshot.get('work'):
                self.render()
        self.window.reload(arrived, owner=self, failed=lambda _: setattr(self, 'busy', False))

    def first_action(self):
        goal, ok = QInputDialog.getMultiLineText(self, '描述一个新动作', '动作、方向和必须保留的画面要素')
        if ok and goal.strip():
            self.window.job(lambda: self.window.client.write(self.window.project_path('/first-action'), {'goal': goal.strip()}),
                            lambda result: self.window.reload(lambda: self.window.go('work', work=result['id'], history=False)), self)

    def render(self):
        old = self.area.verticalScrollBar().value()
        position = None
        clear(self.records)
        self.current = self.window.snapshot.get('work', [])
        visible = self.filter.currentData()
        pending = {'waiting_approval', 'failed', 'paused', 'interrupted', 'acceptance_unknown'}
        active = {'queued', 'running'}
        rows = [item for item in self.current if visible == 'all' or visible == item['state']
                or (visible == 'waiting' and item['state'] in pending) or (visible == 'active' and item['state'] in active)]
        if not rows:
            self.records.addWidget(text('还没有制作记录' if not self.current else '没有符合状态的制作', tone='muted'))
        for work in rows:
            card = QWidget()
            card.setObjectName('outlined')
            if work['id'] == self.focused:
                position = card
                card.setStyleSheet('QWidget#outlined { border-color: palette(text); }')
            content = column(card, margins=(11, 8, 11, 8), gap=4)
            first = row()
            first.addWidget(text(work.get('title') or work.get('method_name') or work['method'], weight='section', wrap=True), 1)
            first.addWidget(text(WORK_STATES.get(work['state'], work['state']), tone='ready' if work['state'] == 'ready' else 'muted', weight='small'))
            content.addLayout(first)
            if error := work.get('error'):
                content.addWidget(text(error.get('message', ''), tone='error', wrap=True))
            if work.get('base_version_id') and (pair := self.window.find_version(work['base_version_id'])):
                content.addWidget(text('输入  ·  ' + version_name(*pair), tone='muted', weight='small', wrap=True))
            tools = row()
            if work.get('version_id') and (pair := self.window.find_version(work['version_id'])):
                tools.addWidget(button('查看候选', lambda pair=pair: self.window.review(pair[0]['id'], pair[1]['id']), symbol='compare', variant='outline'))
            if work['state'] == 'waiting_approval':
                details = work.get('connection') or {}
                content.addWidget(text(f'{details.get("name", "")}  {details.get("model", "")}'.strip(), tone='muted', weight='small'))
                tools.addWidget(button('批准此请求', lambda work=work: self.control(work, 'approve'), variant='outline'))
            if work['state'] in active | {'waiting_approval'}:
                tools.addWidget(button('停止', lambda work=work: self.control(work, 'stop')))
            if work['state'] in pending - {'waiting_approval'} | {'stopped'}:
                tools.addWidget(button('从原记录恢复', lambda work=work: self.control(work, 'resume')))
            if tools.count():
                tools.addStretch()
                content.addLayout(tools)
            self.records.addWidget(card)
        self.records.addStretch()
        if position:
            self.focused = None
            QTimer.singleShot(0, self, lambda: self.area.ensureWidgetVisible(position))
        else:
            QTimer.singleShot(0, self, lambda: self.area.verticalScrollBar().setValue(old))

    def control(self, work, action):
        body = {'action': action}
        if action == 'approve':
            active = work.get('connection') or {}
            prompt = f'使用 {active.get("name", "已配置连接")} 提交「{work.get("title") or work["method"]}」？'
            if QMessageBox.question(self, '批准制作', prompt) != QMessageBox.StandardButton.Yes:
                return
            body['proposal_hash'] = work.get('proposal_hash')
        self.window.job(lambda: self.window.client.write(f'/work-orders/{work["id"]}/control', body), lambda _: self.refresh(), self)


class PipelinePage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.methods = []
        self.group = ''
        layout = column(self, margins=(22, 16, 22, 16))
        header = row()
        header.addWidget(text('美术管线', weight='title'), 1)
        self.search = search('搜索工作流')
        self.search.setMaximumWidth(320)
        header.addWidget(self.search)
        layout.addLayout(header)
        body = row(gap=12)
        self.list = QListWidget()
        self.list.setAccessibleName('可用工作流目录')
        self.list.currentItemChanged.connect(lambda current, _: self.show_method(current.data(Qt.ItemDataRole.UserRole) if current else None))
        self.list.itemActivated.connect(lambda item: window.method(method_id=item.data(Qt.ItemDataRole.UserRole)['id']))
        body.addWidget(self.list, 1)
        right = QWidget()
        right.setObjectName('inspector')
        self.details = column(right, margins=(16, 10, 9, 12))
        self.detail_scroll = scroll(right)
        self.detail_scroll.setMinimumWidth(300)
        body.addWidget(self.detail_scroll, 1)
        layout.addLayout(body, 1)
        self.search.textChanged.connect(self.fill)
        self.sidebar = QWidget()
        self.sidebar.setObjectName('sidebar')
        side = column(self.sidebar, margins=(9, 13, 9, 10), gap=3)
        side.addWidget(text('工作流', weight='section'))
        self.section_buttons = {}
        for group in ['全部管线', *(name for name, _ in METHOD_GROUPS)]:
            item = button(group, lambda group=group: self.set_group(group), variant='nav')
            item.setCheckable(True)
            self.section_buttons[group] = item
            side.addWidget(item)
        side.addStretch()
        window.job(lambda: window.client.read(window.project_path('/methods')), self.loaded, self)

    def loaded(self, data):
        self.methods = data['methods']
        self.fill()

    def set_group(self, group):
        self.group = group
        self.fill()

    def fill(self):
        for key, item in self.section_buttons.items():
            item.setChecked(key == (self.group or '全部管线'))
        self.list.clear()
        term = self.search.text().casefold()
        prefixes = dict(METHOD_GROUPS).get(self.group)
        for method in self.methods:
            if prefixes and not method['id'].startswith(prefixes):
                continue
            if term not in f'{method.get("name")} {method.get("description")} {method["id"]}'.casefold():
                continue
            label = method.get('name') or method['id']
            item = QListWidgetItem(label)
            item.setSizeHint(QSize(160, 35))
            item.setData(Qt.ItemDataRole.UserRole, method)
            self.list.addItem(item)

    def show_method(self, method):
        clear(self.details)
        if not method:
            self.details.addWidget(text('选择一项工作流查看输入、产物和检查。', tone='muted', wrap=True))
            self.details.addStretch()
            return
        self.details.addWidget(text(method.get('name') or method['id'], weight='title', wrap=True))
        self.details.addWidget(text(method.get('description', ''), wrap=True))
        self.details.addWidget(text(method.get('reason') or ('本地可用' if method.get('available') else method.get('status', '')), tone='muted', wrap=True))
        self.details.addWidget(button('准备本次制作', lambda: self.window.method(method_id=method['id']), variant='primary'))
        experience = method.get('experience') or {}
        for key, label in [('steps', '操作'), ('checks', '结果检查'), ('limits', '适用范围')]:
            if values := experience.get(key):
                self.details.addWidget(divider())
                self.details.addWidget(text(label, weight='section'))
                for value in values:
                    self.details.addWidget(text(value, wrap=True))
        self.details.addStretch()


FIELD_NAMES = {'x': '左侧', 'y': '上方', 'width': '宽度', 'height': '高度', 'cell_width': '单格宽度', 'cell_height': '单格高度',
               'count': '帧数', 'columns': '列数', 'loop': '循环', 'sampling': '采样方式', 'durations_ms': '帧时长（毫秒）',
               'anchor': '锚点 [x,y]', 'prompt': '生成要求', 'quality': '生成质量', 'size': '尺寸',
               'target_duration_ms': '目标总时长', 'name': '资源名称'}


class MethodDialog(QDialog):
    def __init__(self, window, methods, method_id=None, version=None, region=None):
        super().__init__(window)
        self.window, self.region = window, region
        self.params = {}
        self.setWindowTitle('准备制作')
        self.resize(625, 640)
        layout = column(self, gap=10, margins=(16, 14, 16, 14))
        top = QFormLayout()
        self.method = QComboBox()
        self.method.setObjectName('method-picker')
        for method in methods:
            self.method.addItem(method.get('name') or method['id'], method)
        index = next((idx for idx, item in enumerate(methods) if item['id'] == method_id), 0)
        self.method.setCurrentIndex(index)
        self.base = QComboBox()
        self.base.setObjectName('source-picker')
        self.base.addItem('选择具体版本', None)
        for asset in window.snapshot['assets']:
            if asset.get('trashed'):
                continue
            for v in asset['versions']:
                self.base.addItem(f'{asset["name"]}  ·  {version_name(asset, v)}', v)
                if version and v['id'] == version['id']:
                    self.base.setCurrentIndex(self.base.count() - 1)
        self.title = QLineEdit()
        self.title.setMaxLength(60)
        self.title.setPlaceholderText('默认沿用输入作品名')
        top.addRow('工序', self.method)
        top.addRow('输入版本', self.base)
        top.addRow('候选名称', self.title)
        layout.addLayout(top)
        self.description = text('', tone='muted', wrap=True)
        layout.addWidget(self.description)
        fields = QWidget()
        self.form = QFormLayout(fields)
        self.form.setContentsMargins(0, 1, 8, 1)
        layout.addWidget(scroll(fields), 1)
        self.advanced = QPlainTextEdit()
        self.advanced.setPlaceholderText('JSON 对象，可补充复杂参数')
        self.advanced.setFixedHeight(95)
        self.advanced.hide()
        layout.addWidget(button('高级参数', lambda: self.advanced.setVisible(not self.advanced.isVisible())))
        layout.addWidget(self.advanced)
        self.alert = text('', tone='error', wrap=True)
        layout.addWidget(self.alert)
        foot = row()
        foot.addStretch()
        foot.addWidget(button('取消', self.reject))
        foot.addWidget(button('提交制作', self.submit, variant='primary', name='submit-method'))
        layout.addLayout(foot)
        self.method.currentIndexChanged.connect(self.build_form)
        self.base.currentIndexChanged.connect(self.build_form)
        self.build_form()

    def build_form(self):
        while self.form.rowCount():
            self.form.removeRow(0)
        self.params = {}
        self.refs = {}
        method = self.method.currentData() or {}
        source = self.base.currentData() or {}
        identifier = method.get('id')
        self.retime = identifier == 'local.refine@1' and bool((source.get('manifest') or {}).get('frames'))
        self.description.setText(method.get('description', ''))
        if self.retime:
            total = len(source['manifest']['frames'])
            self.description.setText('调整指定帧的显示时长。原帧图像、锚点与事件会继续沿用。')
            self.add('first', '起始帧', {'type': 'integer', 'minimum': 1, 'maximum': total}, 1)
            self.add('last', '结束帧', {'type': 'integer', 'minimum': 1, 'maximum': total}, total)
            self.add('duration_ms', '每帧时长（毫秒）', {'type': 'integer', 'minimum': 11, 'maximum': 30000}, 150)
            return
        default = {}
        if identifier == 'local.crop@1':
            default = self.region or {'x': 0, 'y': 0, 'width': source.get('width', 64), 'height': source.get('height', 64)}
        elif identifier == 'local.resize@1':
            default = {'width': source.get('width', 64), 'height': source.get('height', 64), 'sampling': 'lanczos'}
        elif identifier == 'sequence.sheet@1' and self.window.snapshot['project'].get('kind') == 'experiment' and self.window.project_title.startswith('Moss Signal · 拆帧练习'):
            default = {'cell_width': 32, 'cell_height': 32, 'count': 4, 'columns': 4, 'durations_ms': [80, 100, 80, 120], 'loop': True, 'anchor': [16, 29]}
        elif identifier in ('provider.generate@1', 'provider.edit@1'):
            default = {'quality': 'low'}
        schema = method.get('params_schema') or {}
        for field, spec in schema.get('properties', {}).items():
            self.add(field, FIELD_NAMES.get(field, field), spec, default.get(field), field in schema.get('required', []))
        for role in method.get('input_roles') or []:
            if not isinstance(role, str) or role == 'source' or ' ' in role or role.endswith('...'):
                continue
            combo = QComboBox()
            combo.addItem('无', None)
            for idx in range(1, self.base.count()):
                combo.addItem(self.base.itemText(idx), self.base.itemData(idx))
            self.refs[role] = combo
            self.form.addRow('输入 · ' + role, combo)

    def add(self, field, title, spec, default, required=False):
        kind, choices = spec.get('type'), spec.get('enum')
        if choices:
            widget = QComboBox()
            widget.addItem('默认', None)
            for choice in choices:
                widget.addItem(str(choice), choice)
            widget.setCurrentIndex(max(0, widget.findData(default)))
            read = widget.currentData
        elif kind == 'integer' and (required or default is not None):
            widget = QSpinBox()
            minimum = int(spec.get('minimum', 0))
            widget.setRange(minimum, min(int(spec.get('maximum', 1_000_000)), 1_000_000))
            widget.setValue(int(default if default is not None else minimum))
            read = widget.value
        elif kind == 'boolean' and default is not None:
            widget = QCheckBox()
            widget.setChecked(default)
            read = widget.isChecked
        else:
            widget = QLineEdit()
            if default is not None:
                widget.setText(default if kind == 'string' else json.dumps(default, ensure_ascii=False))
            def read(widget=widget, kind=kind, required=required):
                value = widget.text().strip()
                if not value:
                    return '' if required and kind == 'string' else None
                return value if kind == 'string' else json.loads(value)
        widget.setObjectName('param-' + field)
        self.params[field] = read
        self.form.addRow(title, widget)

    def submit(self):
        method, source = self.method.currentData(), self.base.currentData()
        if not method:
            return
        try:
            params = {key: value for key, read in self.params.items() if (value := read()) is not None}
            if self.retime:
                if params['first'] > params['last']:
                    raise ValueError('起始帧须早于结束帧。')
                params = {'operation': 'retime', 'scope': {'kind': 'frames', 'first': params['first'], 'last': params['last']},
                          'settings': {'duration_ms': params['duration_ms']}}
            if self.advanced.toPlainText().strip():
                advanced = json.loads(self.advanced.toPlainText())
                if not isinstance(advanced, dict):
                    raise ValueError('高级参数需要 JSON 对象。')
                params.update(advanced)
            if not source and (method['id'].startswith(('local.', 'sequence.', 'export.')) or method['id'] == 'provider.edit@1'):
                raise ValueError('请选择要使用的输入版本。')
        except ValueError as exc:
            self.alert.setText(str(exc))
            return
        self.payload = {'project_id': self.window.project_id, 'method': method['id'], 'params': params,
                        'refs': [{'role': role, 'version_id': value['id']} for role, entry in self.refs.items() if (value := entry.currentData())]}
        if source:
            self.payload['base_version_id'] = source['id']
        if self.title.text().strip():
            self.payload['title'] = self.title.text().strip()
        self.accept()
