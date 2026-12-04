"""Conversation reading column, composer, and the current work inspector."""
from __future__ import annotations

import json
from math import ceil
import re

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QColor, QTextBlockFormat, QTextCursor, QTextDocument, QTextTable
from PySide6.QtWidgets import QInputDialog, QMenu, QPlainTextEdit, QSizePolicy, QTextBrowser, QWidget

from .ui import ArtPreview, button, clear, column, divider, display_title, row, scroll, search, text

ACTIVE = {'queued', 'waiting', 'running', 'streaming', 'waiting_work', 'waiting_decision'}
STATUS = {'queued': '已排队', 'running': '正在执行', 'streaming': '正在回应', 'waiting_work': '等待制作',
          'waiting_decision': '待确认', 'ready': '候选待审', 'partial': '已有部分成果', 'revision': '需要返工',
          'scope': '待确认范围', 'working': '正在制作', 'approval': '等待批准', 'interrupted': '已中断', 'stopped': '已停止'}


def branch(messages, head):
    lookup = {message['id']: message for message in messages}
    result = []
    seen = set()
    while head in lookup and head not in seen:
        seen.add(head)
        message = lookup[head]
        result.append(message)
        head = message.get('parent_id')
    return list(reversed(result))


class Composer(QPlainTextEdit):
    send = Signal()

    def __init__(self):
        super().__init__()
        self.ime = False
        self.setObjectName('chat-composer')
        self.setAccessibleName('给美术助手的消息')
        self.setPlaceholderText('继续讨论，或描述要制作、修改的内容…')
        self.setFixedHeight(92)
        self.setStyleSheet('QPlainTextEdit, QPlainTextEdit:focus { background: transparent; border: none; padding: 5px 5px 0; }')

    def inputMethodEvent(self, event):
        self.ime = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier and not self.ime:
            self.send.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class MarkdownWidget(QTextBrowser):
    def __init__(self, value, theme):
        super().__init__()
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        document = self.document()
        font = document.defaultFont()
        font.setPixelSize(15)
        document.setDefaultFont(font)
        document.setDocumentMargin(0)
        # Render text and tables while keeping imported HTML and remote resources inert.
        value = re.sub(r'!\[([^]]*)\]\([^\n)]*\)', r'\1', value)
        document.setMarkdown(value, QTextDocument.MarkdownFeature.MarkdownDialectGitHub | QTextDocument.MarkdownFeature.MarkdownNoHTML)
        cursor = QTextCursor(document)
        format = QTextBlockFormat()
        format.setLineHeight(145, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.mergeBlockFormat(format)
        for frame in document.rootFrame().childFrames():
            if isinstance(frame, QTextTable):
                table = frame.format()
                table.setCellPadding(4)
                table.setBorderBrush(QColor(theme.line))
                frame.setFormat(table)
        self.setStyleSheet('QTextBrowser { background: transparent; border: 0; padding: 0; }')
        self.document().documentLayout().documentSizeChanged.connect(self.resize_document)
        QTimer.singleShot(0, self, self.resize_document)

    def resize_document(self, *_args):
        height = ceil(self.document().size().height()) + 3
        if self.height() != height:
            self.setFixedHeight(height)

    def loadResource(self, _kind, _name):
        return None


class Conversation(QWidget):
    def __init__(self, window, conversation_id=None, attach=None, message=None):
        super().__init__()
        self.window, self.project = window, window.project_id
        self.conversation_id = conversation_id
        self.pending_reference = attach
        self.message_target = message
        self.state, self.listing, self.refs = None, [], []
        self.reply_to = None
        self.draft_loaded_for = None
        self.reading = False
        self.sending = False
        self.inspector_tab = 'work'
        self.settings_key = f'chat/{self.project}'
        layout = column(self, gap=0)
        self.body = row(gap=0)
        layout.addLayout(self.body, 1)
        self.reader = QWidget()
        reader_layout = column(self.reader, gap=0)
        self.messages_root = QWidget()
        self.messages = column(self.messages_root, margins=(24, 24, 24, 12), gap=16)
        self.timeline = scroll(self.messages_root)
        self.timeline.setObjectName('chat-timeline')
        reader_layout.addWidget(self.timeline, 1)
        self.compose_host = QWidget()
        compose_outer = row(self.compose_host, margins=(24, 3, 24, 14))
        compose_outer.addStretch(1)
        self.compose_box = QWidget()
        self.compose_box.setObjectName('composer')
        self.compose_box.setMaximumWidth(688)
        self.compose_box.setMinimumWidth(365)
        compose_outer.addWidget(self.compose_box, 100)
        compose_outer.addStretch(1)
        compose = column(self.compose_box, margins=(10, 7, 10, 8), gap=3)
        self.refs_row = row()
        compose.addLayout(self.refs_row)
        self.input = Composer()
        self.input.send.connect(self.send_or_stop)
        self.input.textChanged.connect(self.save_draft)
        compose.addWidget(self.input)
        commands = row()
        commands.addWidget(button('', self.add_attachment, variant='icon', symbol='plus', tip='引用作品版本'))
        commands.addStretch()
        self.model = button('项目默认  ▾', self.model_menu, name='chat-model')
        commands.addWidget(self.model)
        self.send_button = button('', self.send_or_stop, variant='icon', symbol='forward', tip='发送消息', name='send-chat')
        commands.addWidget(self.send_button)
        compose.addLayout(commands)
        reader_layout.addWidget(self.compose_host)
        self.body.addWidget(self.reader, 1)
        self.inspector = QWidget()
        self.inspector.setObjectName('inspector')
        self.inspector.setFixedWidth(292)
        self.inspector_layout = column(self.inspector, margins=(10, 6, 10, 7), gap=4)
        self.body.addWidget(self.inspector)
        self.inspector.setVisible(window.settings.value('chat/inspector', True, bool))
        self.sidebar = QWidget()
        outline = column(self.sidebar, margins=(10, 10, 10, 12), gap=8)
        head = row()
        head.addWidget(text('美术工作台', weight='section'), 1)
        head.addWidget(button('', self.create, variant='icon', symbol='plus', tip='新建会话', name='new-chat'))
        outline.addLayout(head)
        self.search = search('搜索会话')
        self.search.textChanged.connect(self.draw_sidebar)
        outline.addWidget(self.search)
        outline.addWidget(text(window.project_title, tone='muted', weight='small', wrap=True))
        history = QWidget()
        self.history = column(history, gap=3)
        outline.addWidget(scroll(history), 1)
        self.sidebar.setObjectName('sidebar')
        self.model_state = {}
        self.poll = QTimer(self, interval=1050)
        self.poll.timeout.connect(self.read_current)
        self.window.job(lambda: window.client.read(window.project_path('/conversations')), self.list_loaded, self)
        self.render()

    def list_loaded(self, data):
        self.listing = data['conversations']
        if self.conversation_id not in {item['id'] for item in self.listing}:
            saved = self.window.settings.value(self.settings_key + '/current', '', str)
            self.conversation_id = next((c['id'] for c in self.listing if c['id'] == saved), self.listing[0]['id'] if self.listing else None)
        self.draw_sidebar()
        if self.conversation_id:
            self.load_draft()
            self.read_current()
            self.read_models()
            self.poll.start()

    def draw_sidebar(self, *_):
        clear(self.history)
        for entry in self.listing:
            if self.search.text().casefold() not in entry['title'].casefold():
                continue
            title = entry['title']
            item = button(title if len(title) < 15 else title[:14] + '…',
                          lambda entry=entry: self.window.go('chat', conversation_id=entry['id']), variant='nav', tip=title)
            item.setCheckable(True)
            item.setChecked(entry['id'] == self.conversation_id)
            self.history.addWidget(item)
        self.history.addStretch()

    def refresh_header(self):
        if self.state:
            self.window.set_page_subtitle(self.state['title'], self.session_menu)

    def session_menu(self, anchor):
        menu = QMenu(anchor)
        menu.addAction('新建会话', self.create)
        menu.addAction('复制会话编号', lambda: self.window.copy(self.conversation_id))
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    def create(self):
        title, ok = QInputDialog.getText(self, '新建会话', '会话名称', text='新的美术讨论')
        if ok and title.strip():
            self.create_conversation(title.strip())

    def create_conversation(self, title):
        self.window.job(lambda: self.window.client.write(self.window.project_path('/conversations'), {'title': title}),
                        lambda result: self.window.go('chat', conversation_id=result['id'], attach=self.pending_reference), self)

    def load_draft(self):
        self.window.settings.setValue(self.settings_key + '/current', self.conversation_id)
        stored = self.window.settings.value(self.settings_key + '/draft/' + self.conversation_id, '{}', str)
        try:
            draft = json.loads(stored)
        except ValueError:
            draft = {}
        self.refs = draft.get('refs', [])
        self.reply_to = draft.get('reply_to')
        if self.pending_reference and not any(ref['version_id'] == self.pending_reference for ref in self.refs):
            self.refs.append({'version_id': self.pending_reference, 'purpose': 'base'})
        self.draft_loaded_for = self.conversation_id
        self.input.setPlainText(draft.get('text', ''))
        self.render_refs()

    def save_draft(self):
        if self.conversation_id and self.draft_loaded_for == self.conversation_id:
            self.window.settings.setValue(self.settings_key + '/draft/' + self.conversation_id,
                json.dumps({'text': self.input.toPlainText(), 'refs': self.refs, 'reply_to': self.reply_to}, ensure_ascii=False))
        fail = self.sending or (self.active_turn() is None and not self.input.toPlainText().strip())
        self.send_button.setEnabled(not fail)

    def render_refs(self):
        clear(self.refs_row)
        for ref in self.refs:
            pair = self.window.find_version(ref['version_id'])
            self.refs_row.addWidget(button((display_title(*pair) if pair else '固定版本') + ' ×', lambda ref=ref: self.remove_ref(ref)))
        self.refs_row.addStretch()
        self.save_draft()

    def remove_ref(self, ref):
        self.refs.remove(ref)
        self.render_refs()

    def add_attachment(self):
        selected = self.window.pick_version('选择要引用的作品版本')
        if selected:
            self.add_ref(selected['id'])

    def add_ref(self, version):
        if len(self.refs) < 12 and not any(ref['version_id'] == version for ref in self.refs):
            self.refs.append({'version_id': version, 'purpose': 'base'})
            self.render_refs()
        self.input.setFocus()

    def read_models(self):
        self.window.job(lambda: self.window.client.read(f'/conversations/{self.conversation_id}/settings'), self.got_models, self)

    def got_models(self, value):
        self.model_state = value
        current = value.get('resolved', {}).get('chat', {})
        self.model.setText((current.get('name') or '项目默认') + '  ▾')

    def model_menu(self):
        def show(data):
            menu = QMenu(self)
            menu.addAction('项目默认', lambda: self.set_model({'mode': 'inherit'}))
            for connection in data.get('connections', []):
                if connection['kind'] == 'chat':
                    menu.addAction(connection['name'], lambda connection=connection: self.set_model({'mode': 'explicit',
                        'connection_id': connection['id'], 'connection_rev': connection['config_version']}))
            menu.addSeparator()
            menu.addAction('模型与连接', lambda: self.window.go('settings', section='models'))
            menu.exec(self.model.mapToGlobal(self.model.rect().topLeft()))
        self.window.job(lambda: self.window.client.read('/connections'), show, self)

    def set_model(self, choice):
        old = self.model_state
        body = {'choices': {**old.get('choices', {}), 'chat': choice}, 'expected_rev': old.get('settings_rev', 0)}
        self.window.job(lambda: self.window.client.write(f'/conversations/{self.conversation_id}/settings', body), self.got_models, self)

    def read_current(self):
        if self.reading or not self.conversation_id:
            return
        self.reading = True
        def arrived(value):
            self.reading = False
            if self.state != value:
                old_count = len(self.state.get('activities', [])) if self.state else 0
                self.state = value
                if old_count or value.get('activities'):
                    self.window.reload(self.render, owner=self)
                else:
                    self.render()
            self.refresh_header()
        def failed(exc):
            self.reading = False
            self.window.notice(str(exc))
        self.window.job(lambda: self.window.client.read(f'/conversations/{self.conversation_id}'), arrived, self, failed=failed)

    def active_turn(self):
        return next((turn for turn in reversed((self.state or {}).get('turns', [])) if turn['state'] in ACTIVE), None)

    def send_or_stop(self):
        if not self.conversation_id or self.sending or not self.state:
            return
        if active := self.active_turn():
            self.window.job(lambda: self.window.client.write(f'/turns/{active["id"]}/control', {'action': 'stop'}),
                            lambda _: self.read_current(), self)
            return
        value = self.input.toPlainText().strip()
        if not value:
            return
        self.sending = True
        self.save_draft()
        body = {'text': value, 'entry_action': 'send', 'refs': list(self.refs), 'parent_id': self.reply_to or self.state['head_id']}
        if self.model_state.get('settings_rev') is not None:
            body['settings_rev'] = self.model_state['settings_rev']

        def sent(_):
            self.sending = False
            if self.input.toPlainText().strip() == value and self.refs == body['refs']:
                self.refs = []
                self.reply_to = None
                self.input.clear()
                self.render_refs()
            self.read_current()

        def failed(error):
            self.sending = False
            self.save_draft()
            self.window.notice(str(error))

        self.window.job(lambda: self.window.client.write(f'/conversations/{self.conversation_id}/messages', body), sent, self, failed=failed)

    def render(self):
        scrollbar = self.timeline.verticalScrollBar()
        previous = scrollbar.value()
        stick = scrollbar.maximum() - previous < 35
        clear(self.messages)
        self.message_widgets = {}
        self.compose_host.setVisible(bool(self.conversation_id))
        if not self.state:
            self.messages.addStretch(1)
            panel = QWidget()
            center = column(panel)
            center.setAlignment(Qt.AlignmentFlag.AlignCenter)
            center.addWidget(text('美术对话', weight='title'), 0, Qt.AlignmentFlag.AlignCenter)
            center.addWidget(button('开始对话', self.create, variant='primary', name='start-chat'), 0, Qt.AlignmentFlag.AlignCenter)
            self.messages.addWidget(panel)
            self.messages.addStretch(1)
        else:
            contents = branch(self.state['messages'], self.state.get('head_id'))
            activity_by_anchor = {task.get('anchor_message_id') or task['message_id']: task for task in self.tasks_for_branch(contents)}
            self.messages.addStretch(1)
            for message in contents:
                if not message['text'] and message['id'] not in activity_by_anchor:
                    continue
                self.render_message(message, activity_by_anchor.get(message['id']))
            turn = (self.state.get('turns') or [None])[-1]
            if turn and turn.get('error'):
                error = turn['error']
                self.messages.addWidget(text(error.get('message', '') if isinstance(error, dict) else error, tone='warning', wrap=True))
        if active := self.active_turn():
            self.send_button.setText('■')
            self.send_button.setToolTip('停止 ' + STATUS.get(active['state'], '任务'))
        else:
            self.send_button.setText('')
            self.send_button.setToolTip('发送消息')
        self.save_draft()
        self.render_inspector()

        def position():
            if self.message_target in self.message_widgets:
                self.timeline.ensureWidgetVisible(self.message_widgets[self.message_target])
                self.message_target = None
            else:
                scrollbar.setValue(scrollbar.maximum() if stick else min(previous, scrollbar.maximum()))
        QTimer.singleShot(0, self, position)

    def render_message(self, message, task):
        user = message['role'] == 'user'
        container = QWidget()
        lane = row(container)
        lane.addStretch(1)
        reading = QWidget()
        reading.setMaximumWidth(688)
        lane.addWidget(reading, 100)
        lane.addStretch(1)
        structure = column(reading, gap=7)
        if user:
            bubble = QWidget()
            bubble.setObjectName('bubble')
            bubble.setMaximumWidth(505)
            bubble_layout = column(bubble, margins=(13, 10, 13, 10), gap=4)
            value = text(message['text'], wrap=True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            bubble_layout.addWidget(value)
            structure.addWidget(bubble, 0, Qt.AlignmentFlag.AlignRight)
        else:
            structure.addWidget(MarkdownWidget(message['text'], self.window.theme))
        if task:
            latest = self.candidate(task)
            if latest:
                line = row(gap=9)
                thumbnail = ArtPreview(self.window, self.window.images.preview(latest[1], 96), inset=3)
                thumbnail.setFixedSize(47, 37)
                line.addWidget(thumbnail)
                line.addWidget(text(display_title(*latest), weight='section', wrap=True), 1)
                line.addWidget(button('查看对比', lambda: self.window.review(latest[0]['id'], latest[1]['id']), symbol='forward'))
                card = QWidget()
                card.setObjectName('outlined')
                card_layout = column(card, margins=(8, 4, 8, 4))
                card_layout.addLayout(line)
                structure.addWidget(card)
        self.message_widgets[message['id']] = container
        self.messages.addWidget(container)

    def candidate(self, task):
        for variant in reversed(task.get('versions', [])):
            if pair := self.window.find_version(variant['id']):
                return pair
        return None

    def tasks_for_branch(self, messages):
        indices = {message['id']: i for i, message in enumerate(messages)}
        newest = {}
        for task in self.state.get('activities', []):
            if task['message_id'] not in indices:
                continue
            root = task.get('root_id') or task['id']
            before = newest.get(root)
            if before is None or indices[task['message_id']] >= indices[before['message_id']]:
                newest[root] = task
        return sorted(newest.values(), key=lambda task: indices[task['message_id']])

    def toggle_inspector(self):
        shown = not self.inspector.isVisible()
        self.inspector.setVisible(shown)
        self.window.settings.setValue('chat/inspector', shown)

    def render_inspector(self):
        clear(self.inspector_layout)
        tabs = row(gap=2)
        for key, title in [('work', '本次制作'), ('versions', '版本')]:
            tab = button(title, lambda key=key: self.pick_tab(key), symbol='work' if key == 'work' else 'layers')
            tab.setCheckable(True)
            tab.setChecked(key == self.inspector_tab)
            tabs.addWidget(tab)
        tabs.addStretch()
        self.inspector_layout.addLayout(tabs)
        self.inspector_layout.addWidget(divider())
        inner = QWidget()
        details = column(inner, margins=(3, 10, 3, 10), gap=8)
        self.inspector_layout.addWidget(scroll(inner), 1)
        if self.state:
            tasks = self.tasks_for_branch(branch(self.state['messages'], self.state.get('head_id')))
            if self.inspector_tab == 'work':
                for task in reversed(tasks):
                    self.task_item(details, task)
            else:
                used = set()
                for task in reversed(tasks):
                    for result in reversed(task.get('versions', [])):
                        if result['id'] not in used and (pair := self.window.find_version(result['id'])):
                            self.version_item(details, pair)
                            used.add(result['id'])
            if not tasks:
                details.addWidget(text('当前会话还没有制作记录。', tone='muted', wrap=True))
        details.addStretch()

    def pick_tab(self, key):
        self.inspector_tab = key
        self.render_inspector()

    def task_item(self, layout, task):
        layout.addWidget(text(task['title'], weight='section', wrap=True))
        state = STATUS.get(task['status'], STATUS.get(task['state'], task['status']))
        layout.addWidget(text(state, tone='warning' if task.get('decision') else 'muted', weight='small'))
        if decision := task.get('decision'):
            layout.addWidget(text(decision['summary'], tone='muted', wrap=True))
        if pair := self.candidate(task):
            self.version_item(layout, pair, title=False)
        for remaining in task.get('pending_outputs', []):
            layout.addWidget(text(remaining + ' · 待完成', tone='muted', weight='small', wrap=True))
        if task['state'] == 'needs_decision':
            layout.addWidget(button('按此计划制作', lambda: self.plan_decision(task, 'confirm'), variant='outline'))
            layout.addWidget(button('保留讨论', lambda: self.plan_decision(task, 'dismiss')))
        if task['state'] == 'blocked' and decision:
            for option in decision.get('options', []):
                layout.addWidget(button(option['label'], lambda option=option: self.resolve(task, decision, option)))
        layout.addWidget(divider())

    def plan_decision(self, task, decision):
        body = {'rev': task['rev'], 'proposal_hash': task['proposal_hash'], 'decision': decision}
        self.window.job(lambda: self.window.client.write(f'/plans/{task["id"]}/decision', body), lambda _: self.read_current(), self)

    def resolve(self, task, decision, option):
        body = {'rev': task['rev'], 'decision_hash': decision['hash'], 'option_id': option['id']}
        self.window.job(lambda: self.window.client.write(f'/plans/{task["id"]}/resolve-review', body), lambda _: self.read_current(), self)

    def version_item(self, layout, pair, title=True):
        asset, version = pair
        if title:
            layout.addWidget(text(display_title(*pair), weight='section', wrap=True))
        preview = ArtPreview(self.window, self.window.images.preview(version, 420), inset=7)
        preview.setFixedHeight(147)
        layout.addWidget(preview)
        tools = row()
        tools.addWidget(button('查看对比', lambda: self.window.review(asset['id'], version['id']), symbol='compare'))
        tools.addWidget(button('引用到对话', lambda: self.add_ref(version['id']), symbol='book'))
        tools.addStretch()
        layout.addLayout(tools)

    def hideEvent(self, event):
        self.poll.stop()
        super().hideEvent(event)
