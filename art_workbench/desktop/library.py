"""Native asset gallery, version inspector, and classified batch intake."""
from __future__ import annotations

from pathlib import Path
import re

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QListView, QListWidget, QListWidgetItem, QLineEdit, QMenu, QSpinBox,
                               QStyledItemDelegate, QStyle, QWidget)

from .ui import ArtPreview, button, clear, column, divider, display_title, preferred, row, scroll, search, text, version_kind, version_name

ID = Qt.ItemDataRole.UserRole
IMAGE = ID + 1
DETAIL = ID + 2
STATUS = ID + 3
MEDIA_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.mp4', '.zip'}


class AssetDelegate(QStyledItemDelegate):
    def __init__(self, gallery):
        super().__init__(gallery)
        self.gallery = gallery

    def sizeHint(self, _option, _entry):
        if self.gallery.viewMode() == QListView.ViewMode.ListMode:
            return QSize(max(140, self.gallery.viewport().width() - 6), 58)
        return QSize(216, 214)

    def paint(self, painter, option, entry):
        theme = self.gallery.window.theme
        in_list = self.gallery.viewMode() == QListView.ViewMode.ListMode
        bounds = QRectF(option.rect.adjusted(1, 1, -1, -1))
        if bounds.isEmpty():
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = option.state & QStyle.StateFlag.State_Selected
        hovering = option.state & QStyle.StateFlag.State_MouseOver
        painter.setPen(QPen(QColor(theme.focus if selected else theme.line), 1))
        painter.setBrush(QColor(theme.selected if selected else theme.hover if hovering else theme.main))
        painter.drawRoundedRect(bounds, 10, 10)
        if in_list:
            media = QRectF(bounds.x() + 7, bounds.y() + 5, 61, bounds.height() - 10)
            caption = QRectF(media.right() + 11, bounds.y() + 8, bounds.width() - 111, 22)
        else:
            media = QRectF(bounds.x() + 5, bounds.y() + 5, bounds.width() - 10, (bounds.width() - 10) * .75)
            caption = QRectF(bounds.x() + 10, media.bottom() + 6, bounds.width() - 20, 23)
        painter.setBrush(QColor(theme.canvas))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(media, 8, 8)
        image = entry.data(IMAGE)
        if isinstance(image, QImage) and not image.isNull():
            pad = 5 if in_list else 10
            limit = media.adjusted(pad, pad, -pad, -pad)
            size = image.size().scaled(limit.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRectF(limit.center().x() - size.width() / 2, limit.center().y() - size.height() / 2, size.width(), size.height())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, min(image.width(), image.height()) >= 96)
            painter.drawImage(target, image)
        painter.setPen(QColor(theme.text))
        title = painter.font()
        title.setWeight(title.Weight.DemiBold)
        painter.setFont(title)
        painter.drawText(caption, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(entry.data(), Qt.TextElideMode.ElideRight, int(caption.width())))
        small = painter.font()
        small.setPixelSize(12)
        small.setWeight(small.Weight.Normal)
        painter.setFont(small)
        second = caption.translated(0, 22)
        painter.setPen(QColor(theme.muted))
        painter.drawText(second, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, entry.data(DETAIL))
        status = entry.data(STATUS)
        if status:
            painter.setPen(QColor(theme.warning if status == '待审' else theme.ready))
            painter.drawText(second, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, '• ' + status)
        painter.restore()


class Gallery(QListWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setObjectName('asset-gallery')
        self.setAccessibleName('项目作品')
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setItemDelegate(AssetDelegate(self))
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalScrollBar().valueChanged.connect(lambda _: self.load_later.start())
        self.visible_urls = {}
        self.loading = set()
        self.load_later = QTimer(self, interval=25, singleShot=True)
        self.load_later.timeout.connect(self.load_visible)

    def layout_mode(self, list_view):
        self.setViewMode(QListView.ViewMode.ListMode if list_view else QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.TopToBottom if list_view else QListView.Flow.LeftToRight)
        self.setWrapping(not list_view)
        self.setSpacing(2 if list_view else 7)
        self.setGridSize(QSize() if list_view else QSize(232, 230))
        self.setMovement(QListView.Movement.Static)
        self.load_later.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.load_later.start()

    def load_visible(self):
        first = self.indexAt(QPoint(8, 8)).row()
        if first < 0:
            first = max(0, self.indexAt(QPoint(15, 19)).row())
        limit = max(18, (self.viewport().height() // 56 + 2) * max(1, self.viewport().width() // 210))
        for index in range(first, min(self.count(), first + limit)):
            entry = self.item(index)
            asset = entry.data(ID)
            url = self.visible_urls[asset]
            if (asset, url) in self.loading:
                continue
            self.loading.add((asset, url))

            def assign(image, asset=asset, url=url, index=index):
                current = self.item(index)
                if current and current.data(ID) == asset and self.visible_urls.get(asset) == url:
                    current.setData(IMAGE, image)

            self.window.images.get(url, assign, self)


class Library(QWidget):
    def __init__(self, window, *, asset_id=None):
        super().__init__()
        self.window = window
        self.asset_id = asset_id
        self.project = window.project_id
        self.info = window.art
        self.assets = {a['id']: a for a in window.snapshot['assets'] if not a.get('trashed') and a.get('versions')}
        self.pref = f'library/{self.project}'
        self.setAcceptDrops(True)
        layout = column(self, margins=(23, 17, 21, 14), gap=11)
        header = row()
        header.addWidget(text('作品', weight='title'), 1)
        header.addWidget(button('导入素材', self.import_media, symbol='upload', variant='primary', name='import-material'))
        layout.addLayout(header)
        tools = row()
        self.filter = search('搜索作品、动作或版本')
        self.filter.setText(window.settings.value(self.pref + '/query', '', str))
        self.filter.textChanged.connect(self.fill_gallery)
        tools.addWidget(self.filter, 1)
        self.category = QComboBox()
        self.category.setAccessibleName('素材类别')
        self.category.addItem('所有类别', '')
        for key, name in self.info.get('categories', {}).items():
            self.category.addItem(name, key)
        self.category.setCurrentIndex(max(0, self.category.findData(window.settings.value(self.pref + '/category', '', str))))
        self.category.currentIndexChanged.connect(self.fill_gallery)
        tools.addWidget(self.category)
        self.character = QComboBox()
        self.character.setAccessibleName('所属角色')
        self.character.addItem('所有角色', '')
        for item in self.info.get('characters', []):
            self.character.addItem(item['name'], item['id'])
        self.character.setCurrentIndex(max(0, self.character.findData(window.settings.value(self.pref + '/character', '', str))))
        self.character.currentIndexChanged.connect(self.fill_gallery)
        tools.addWidget(self.character)
        self.batch = QComboBox()
        self.batch.setAccessibleName('导入批次')
        self.batch.addItem('所有批次', None)
        for batch in self.info.get('batches', []):
            self.batch.addItem(f'{batch["created_at"][:10]} · {batch["count"]} 件', batch['id'])
        self.batch.currentIndexChanged.connect(self.fill_gallery)
        tools.addWidget(self.batch)
        self.grid_toggle = button('', lambda: self.set_layout(False), variant='icon', symbol='grid', tip='网格视图')
        self.list_toggle = button('', lambda: self.set_layout(True), variant='icon', symbol='list', tip='列表视图')
        for toggle in (self.grid_toggle, self.list_toggle):
            toggle.setCheckable(True)
            tools.addWidget(toggle)
        layout.addLayout(tools)
        layout.addWidget(divider())
        body = row(gap=12)
        self.gallery = Gallery(window)
        self.gallery.itemSelectionChanged.connect(self.selection)
        self.gallery.itemActivated.connect(lambda item: window.review(item.data(ID)))
        self.gallery.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.gallery.customContextMenuRequested.connect(self.context_menu)
        body.addWidget(self.gallery, 1)
        details = QWidget()
        self.details = column(details, margins=(11, 3, 4, 6), gap=8)
        details.setObjectName('inspector')
        self.panel = scroll(details)
        self.panel.setFixedWidth(239)
        body.addWidget(self.panel)
        layout.addLayout(body, 1)
        self.info_line = text('', tone='muted', weight='small')
        layout.addWidget(self.info_line)
        self.set_layout(window.settings.value(self.pref + '/list', False, bool))
        self.fill_gallery()

    def set_layout(self, listing):
        self.window.settings.setValue(self.pref + '/list', listing)
        self.list_toggle.setChecked(listing)
        self.grid_toggle.setChecked(not listing)
        self.gallery.layout_mode(listing)

    def fill_gallery(self):
        query, kind, char = self.filter.text(), self.category.currentData(), self.character.currentData()
        self.window.settings.setValue(self.pref + '/query', query)
        self.window.settings.setValue(self.pref + '/category', kind)
        self.window.settings.setValue(self.pref + '/character', char)
        classifications = self.info.get('classifications', {})
        only_batch = next((item for item in self.info.get('batches', []) if item['id'] == self.batch.currentData()), None)
        only_ids = {item['asset_id'] for item in only_batch['items']} if only_batch else None
        keep = {item.data(ID) for item in self.gallery.selectedItems()} | ({self.asset_id} if self.asset_id else set())
        self.gallery.blockSignals(True)
        self.gallery.clear()
        self.gallery.visible_urls.clear()
        self.gallery.loading.clear()
        for asset in reversed(list(self.assets.values())):
            asset_id = asset['id']
            classification = classifications.get(asset_id, {})
            category = classification.get('category', 'uncategorized')
            if (kind and category != kind) or (char and char != classification.get('character_id')) or (only_ids is not None and asset_id not in only_ids):
                continue
            versions = asset['versions']
            names = [asset['name'], asset.get('group_name'), asset.get('slot'), *asset.get('tags', []),
                     *(v.get('title') for v in versions)]
            for version in versions:
                data = version.get('manifest') or {}
                for clip in data.get('clips') or data.get('native_clips') or []:
                    names.extend([clip.get('action'), clip.get('direction'), clip.get('name')])
            if query.strip().casefold() not in ' '.join(filter(None, names)).casefold():
                continue
            version = preferred(asset)
            title = display_title(asset)
            item = QListWidgetItem(title)
            item.setData(ID, asset_id)
            item.setData(DETAIL, self.info.get('categories', {}).get(category, version_kind(version)) if category != 'uncategorized' else version_kind(version))
            adopted = asset['adoption'].get('version_id')
            latest = versions[-1]
            status = '待审' if latest['id'] != adopted and (latest.get('parent_id') or latest.get('work_id')) else '已采用' if adopted else ''
            item.setData(STATUS, status)
            item.setToolTip(title)
            self.gallery.visible_urls[asset_id] = self.window.images.preview(version, 320)
            self.gallery.addItem(item)
            item.setSelected(asset_id in keep)
        self.gallery.blockSignals(False)
        self.gallery.load_later.start()
        self.selection()

    def selection(self):
        clear(self.details)
        selected = self.gallery.selectedItems()
        self.info_line.setText(f'{self.gallery.count()} 件作品' + (f'  ·  已选 {len(selected)} 件' if selected else ''))
        self.panel.setVisible(bool(selected))
        if not selected:
            return
        self.details.addWidget(text('作品详情', weight='section'))
        if len(selected) > 1:
            self.details.addWidget(button('批量归类', self.classify, variant='outline'))
            self.details.addStretch()
            return
        asset = self.assets[selected[0].data(ID)]
        version = preferred(asset)
        latest = asset['versions'][-1]
        self.asset_id = asset['id']
        thumb = ArtPreview(self.window, self.window.images.preview(version, 480))
        thumb.setFixedHeight(155)
        self.details.addWidget(thumb)
        self.details.addWidget(text(display_title(asset), weight='section', wrap=True))
        self.details.addWidget(text(f'{version_kind(version)}  ·  {version["width"]} × {version["height"]}', tone='muted', weight='small'))
        self.details.addWidget(button('审阅', lambda: self.window.review(asset['id'], latest['id']), variant='primary', name='library-review'))
        self.details.addWidget(button('快速预览', lambda: self.quick_preview(asset, version), variant='outline'))
        self.details.addWidget(divider())
        self.details.addWidget(text(f'版本 · {len(asset["versions"])}', weight='section'))
        for v in reversed(asset['versions']):
            self.details.addWidget(button(version_name(asset, v), lambda v=v: self.window.review(asset['id'], v['id']), variant='nav'))
        if asset.get('tags'):
            self.details.addWidget(text(' · '.join(asset['tags']), tone='muted', weight='small', wrap=True))
        source = next((work for work in self.window.snapshot.get('work', []) if work['id'] == version.get('work_id')), None)
        if source:
            self.details.addWidget(button('查看制作来源', lambda: self.window.go('work', work=source['id']), symbol='work'))
        self.details.addStretch()

    def context_menu(self, pos):
        item = self.gallery.itemAt(pos)
        if not item:
            return
        asset = self.assets[item.data(ID)]
        if not item.isSelected():
            self.gallery.clearSelection()
            item.setSelected(True)
        menu = QMenu(self)
        menu.addAction('审阅所选作品', lambda: self.window.review(asset['id']))
        menu.addAction('快速预览', lambda: self.quick_preview(asset, preferred(asset)))
        menu.addAction('修改分类和标签', self.classify)
        menu.addAction('归入现有作品的新候选', lambda: self.import_media(asset=asset))
        menu.exec(self.gallery.viewport().mapToGlobal(pos))

    def quick_preview(self, asset, version):
        dialog = QDialog(self)
        dialog.setWindowTitle(display_title(asset, version))
        layout = column(dialog, margins=(14, 13, 14, 14))
        layout.addWidget(ArtPreview(self.window, version['media_url'], inset=14), 1)
        layout.addWidget(button('关闭预览', dialog.accept))
        dialog.resize(790, 552)
        dialog.exec()

    def classify(self):
        items = [self.assets[item.data(ID)] for item in self.gallery.selectedItems()]
        if not items:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('修改分类和标签')
        form = QFormLayout(dialog)
        category = QComboBox()
        category.addItem('保留类别', None)
        for key, label in self.info['categories'].items():
            category.addItem(label, key)
        tags = QLineEdit()
        change = QCheckBox('替换标签')
        form.addRow('分类', category)
        form.addRow(change, tags)
        form.addRow(button('保存归类', dialog.accept, variant='primary'))
        if dialog.exec():
            patch = {}
            if category.currentData():
                patch['category'] = category.currentData()
            if change.isChecked():
                patch['tags'] = [part.strip() for part in re.split('[,，]', tags.text()) if part.strip()]
            if patch:
                patch['assets'] = [dict(id=asset['id'], expected_rev=asset.get('metadata_rev', 0)) for asset in items]
                self.window.job(lambda: self.window.client.write(self.window.project_path('/classify-batch'), patch),
                                lambda _: self.refresh(), self)

    def import_media(self, paths=None, asset=None):
        dialog = ImportDialog(self, paths, asset)
        if not dialog.exec() or not dialog.paths:
            return
        files = tuple(dialog.paths)
        kind, role, fps = dialog.category.currentData(), dialog.character.currentData(), dialog.fps.value()
        title, sequence = dialog.title.text().strip(), dialog.sequence.isChecked()
        project = self.project

        def import_files():
            if asset and not sequence and len(files) != 1:
                raise ValueError('导入到已有作品时，请选择一个文件或一组动画帧。')
            group = {'category': kind, 'character_id': role, **({'asset_id': asset['id']} if asset else {})}
            if sequence:
                result = self.window.client.import_batch(project, [{**group, 'mode': 'sequence', 'fps': fps, 'title': title or files[0].stem, 'paths': files}])
                return len(result['items'])
            images = [p for p in files if p.suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp'}]
            other = [p for p in files if p not in images]
            if asset and other:
                raise ValueError('现有作品的候选可从静态图像或一组动画帧导入。')
            count = 0
            if images:
                result = self.window.client.import_batch(project, [{**group, 'title': p.name, 'paths': [p]} for p in images])
                count = len(result['items'])
            for media in other:
                self.window.client.import_file(project, media)
                count += 1
            return count

        self.window.job(import_files, lambda count: self.refresh(f'已导入 {count} 件作品'), self,
                        failed=lambda exc: self.refresh(str(exc)))

    def refresh(self, message=None):
        if message:
            self.window.notice(message)
        self.window.reload(lambda: self.window.go('library', asset_id=self.asset_id, history=False))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        self.import_media(paths)
        event.acceptProposedAction()


class ImportDialog(QDialog):
    def __init__(self, library, paths=None, asset=None):
        super().__init__(library)
        self.setWindowTitle('导入到 ' + asset['name'] if asset else '导入素材')
        self.resize(630, 470)
        self.paths: list[Path] = []
        layout = column(self, margins=(16, 13, 16, 16))
        header = row()
        header.addWidget(text('导入素材', weight='section'), 1)
        header.addWidget(button('选择文件', self.pick_files, symbol='plus', variant='outline'))
        header.addWidget(button('选择文件夹', self.pick_folder, symbol='folder', variant='outline'))
        layout.addLayout(header)
        body = row(gap=14)
        left = column()
        self.list = QListWidget()
        self.list.setObjectName('import-files')
        left.addWidget(self.list, 1)
        moves = row()
        moves.addWidget(button('上移', lambda: self.move(-1)))
        moves.addWidget(button('下移', lambda: self.move(1)))
        moves.addWidget(button('移除', self.remove))
        left.addLayout(moves)
        body.addLayout(left, 1)
        options = QFormLayout()
        self.category = QComboBox()
        for key, label in library.info.get('categories', {'uncategorized': '未分类'}).items():
            self.category.addItem(label, key)
        self.character = QComboBox()
        self.character.addItem('无', None)
        for role in library.info.get('characters', []):
            self.character.addItem(role['name'], role['id'])
        self.sequence = QCheckBox('合成一个动画序列')
        self.title = QLineEdit()
        self.title.setPlaceholderText('例如 行走')
        self.fps = QSpinBox()
        self.fps.setRange(1, 60)
        self.fps.setValue(library.info.get('settings', {}).get('fps', 12))
        options.addRow('类别', self.category)
        options.addRow('角色', self.character)
        options.addRow(self.sequence)
        options.addRow('作品名称', self.title)
        options.addRow('帧率', self.fps)
        self.sequence.toggled.connect(self.title.setEnabled)
        self.sequence.toggled.connect(self.fps.setEnabled)
        self.title.setEnabled(False)
        self.fps.setEnabled(False)
        body.addLayout(options)
        layout.addLayout(body, 1)
        foot = row()
        self.status = text('', tone='muted', weight='small')
        foot.addWidget(self.status, 1)
        foot.addWidget(button('取消', self.reject))
        self.submit = button('确认导入', self.accept, variant='primary')
        foot.addWidget(self.submit)
        layout.addLayout(foot)
        self.assign(paths or [])

    def pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, '选择美术素材', '', '素材 (*.png *.jpg *.jpeg *.webp *.mp4 *.zip)')
        self.assign(map(Path, paths))

    def pick_folder(self):
        path = QFileDialog.getExistingDirectory(self, '选择素材文件夹')
        if path:
            self.assign([Path(path)])

    def assign(self, paths):
        files = []
        for path in paths:
            files.extend(p for p in (path.iterdir() if path.is_dir() else [path]) if p.is_file() and p.suffix.lower() in MEDIA_SUFFIXES)
        order = lambda path: [(0, int(chunk)) if chunk.isdecimal() else (1, chunk.casefold()) for chunk in re.split(r'(\d+)', path.name)]
        self.paths = list(dict.fromkeys([*self.paths, *sorted(files, key=order)]))
        self.render()

    def render(self, index=-1):
        self.list.clear()
        self.list.addItems([path.name for path in self.paths])
        self.list.setCurrentRow(index)
        self.status.setText(f'{len(self.paths)} 个文件' if self.paths else '可导入图片、视频或帧序列')
        self.submit.setEnabled(bool(self.paths))

    def move(self, distance):
        index = self.list.currentRow()
        other = index + distance
        if index >= 0 and 0 <= other < len(self.paths):
            self.paths[index], self.paths[other] = self.paths[other], self.paths[index]
            self.render(other)

    def remove(self):
        index = self.list.currentRow()
        if index >= 0:
            self.paths.pop(index)
            self.render(min(index, len(self.paths) - 1))
