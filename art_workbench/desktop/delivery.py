"""Preview a fixed delivery against its linked game folder before writing files."""
from base64 import b64decode

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QLineEdit, QMessageBox, QWidget

from .ui import ArtPreview, button, clear, column, divider, row, scroll, text, version_name

STATES = {'add': '新增', 'replace': '替换', 'same': '内容一致', 'conflict': '需确认'}


class GameDelivery(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.project = window.project_id
        self.setWindowTitle('交付到游戏工程')
        self.resize(780, 645)
        layout = column(self, margins=(15, 13, 15, 14))
        layout.addWidget(text(window.art['location']['game_root'], tone='muted', wrap=True))
        self.folder = QLineEdit('art/workbench')
        self.folder.setAccessibleName('工程内目录')
        path = row()
        path.addWidget(text('工程内目录'))
        path.addWidget(self.folder, 1)
        layout.addLayout(path)
        pick = QWidget()
        available = column(pick, gap=2)
        self.selected = {}
        for record in window.snapshot.get('deliveries', []):
            pair = window.find_version(record['version_id'])
            check = QCheckBox((version_name(*pair) if pair else record['version_id']) + '  ·  ' + record['created_at'][:10])
            self.selected[record['id']] = check
            available.addWidget(check)
            check.toggled.connect(self.reset)
        choices = scroll(pick)
        choices.setMaximumHeight(125)
        layout.addWidget(choices)
        self.read = button('预检新增与替换', self.preview, symbol='work', variant='outline')
        layout.addWidget(self.read)
        layout.addWidget(divider())
        result = QWidget()
        self.rows = column(result, gap=4)
        layout.addWidget(scroll(result), 1)
        foot = row()
        self.status = text('', tone='muted', weight='small', wrap=True)
        foot.addWidget(self.status, 1)
        foot.addWidget(button('关闭', self.reject))
        self.apply = button('执行选定交付', self.install, variant='primary')
        foot.addWidget(self.apply)
        layout.addLayout(foot)
        self.folder.textChanged.connect(self.reset)
        self.reset()

    def input(self):
        return {'folder': self.folder.text().strip(), 'delivery_ids': [key for key, check in self.selected.items() if check.isChecked()]}

    def reset(self):
        self.result = None
        self.decisions = {}
        clear(self.rows)
        self.apply.setEnabled(False)
        self.read.setEnabled(bool(self.input()['folder'] and self.input()['delivery_ids']))

    def post(self, operation, data, completed):
        path = f'/projects/{self.project}/game-delivery/{operation}'
        def failed(error):
            self.status.setText(str(error))
            self.reset()
        self.window.job(lambda: self.window.client.write(path, data), completed, self, failed=failed)

    def preview(self):
        data = self.input()
        self.status.setText('正在预检…')
        self.read.setEnabled(False)
        self.post('preview', data, lambda value: self.show_preview(value, data))

    def show_preview(self, result, data):
        self.reset()
        if data != self.input():
            return
        self.result = result
        self.status.setText(f'预检 {len(result["files"])} 个文件')
        for info in result['files']:
            entry = row()
            entry.addWidget(text(info['path'], wrap=True), 1)
            entry.addWidget(text(STATES[info['state']], tone='warning' if info['state'] == 'conflict' else 'muted'))
            if info['state'] == 'conflict':
                picker = QComboBox()
                picker.addItem('选择处理方式', None)
                picker.addItem('保留工程文件', 'keep')
                picker.addItem('替换为交付版', 'replace')
                picker.currentIndexChanged.connect(self.enable_apply)
                self.decisions[info['path']] = picker
                entry.addWidget(button('查看差异', lambda info=info: self.compare(info)))
                entry.addWidget(picker)
            self.rows.addLayout(entry)
            self.rows.addWidget(divider())
        self.rows.addStretch()
        self.enable_apply()

    def enable_apply(self):
        self.apply.setEnabled(bool(self.result) and all(picker.currentData() for picker in self.decisions.values()))

    def compare(self, info):
        data = {**self.input(), 'path': info['path'], 'preview_hash': self.result['preview_hash']}
        self.post('compare', data, self.show_difference)

    def show_difference(self, result):
        dialog = QDialog(self)
        dialog.setWindowTitle(result['path'])
        layout = column(dialog, margins=(14, 12, 14, 12))
        surfaces = row(gap=10)
        for key, title in [('current', '工程文件'), ('incoming', '固定交付')]:
            side = column(gap=6)
            side.addWidget(text(f'{title} · {result.get(key + "_bytes") or 0} B', weight='section'))
            source = result.get(key)
            if source and source.startswith('data:image/png;base64,'):
                image = ArtPreview(self.window)
                image.set_image(QImage.fromData(b64decode(source.split(',', 1)[1])))
                side.addWidget(image, 1)
            else:
                side.addWidget(text('该文件没有图像预览。', tone='muted'), 1)
            surfaces.addLayout(side, 1)
        layout.addLayout(surfaces, 1)
        layout.addWidget(button('关闭', dialog.accept))
        dialog.resize(820, 460)
        dialog.exec()

    def install(self):
        if not self.result:
            return
        if QMessageBox.question(self, '确认交付', f'按预检和所选处理方式写入 {self.result["root"]}？') != QMessageBox.StandardButton.Yes:
            return
        data = {**self.input(), 'preview_hash': self.result['preview_hash'],
                'choices': {path: picker.currentData() for path, picker in self.decisions.items()}}
        self.apply.setEnabled(False)
        self.post('apply', data, self.finished_install)

    def finished_install(self, receipt):
        self.reset()
        self.status.setText(f'交付已登记 · 写入 {receipt["written"]} 个文件')
