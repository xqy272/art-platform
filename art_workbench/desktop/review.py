"""Version comparison, frame playback and version-bound review actions."""
from __future__ import annotations

from bisect import bisect_right
from itertools import accumulate
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QInputDialog, QLabel, QListView, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QSizePolicy, QSlider, QSplitter, QStackedWidget, QWidget)

from .ui import ArtPreview, button, clear, column, display_title, divider, polish, row, scroll, text, version_kind, version_name


class Viewport(QWidget):
    pan_changed = Signal(float, float)
    zoom_requested = Signal(int)
    region_selected = Signal(object)
    frame_requested = Signal(int)
    play_requested = Signal()

    def __init__(self, window, name, editable):
        super().__init__()
        self.window = window
        self.image = QImage()
        self.zoom = None
        self.shift = QPointF()
        self.background = 'neutral'
        self.shared_fit = None
        self.pixel = False
        self.region = None
        self.editable = editable
        self.selecting = False
        self.drag_origin = self.drag_shift = None
        self.setObjectName(name)
        self.setAccessibleName('B 版画布' if editable else 'A 版画布')
        self.setMinimumSize(260, 220)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def fit(self):
        if self.shared_fit is not None:
            return self.shared_fit
        if self.image.isNull():
            return 1.
        return max(.01, min((self.width() - 24) / self.image.width(), (self.height() - 24) / self.image.height(), 8))

    def scale(self):
        scale = self.zoom if self.zoom is not None else self.fit()
        return math.floor(scale) if self.pixel and self.zoom is None and scale > 1 else scale

    def artwork_rect(self):
        w, h = self.image.width() * self.scale(), self.image.height() * self.scale()
        return QRectF((self.width() - w) / 2 + self.shift.x() * w, (self.height() - h) / 2 + self.shift.y() * h, w, h)

    def paintEvent(self, _event):
        painter = QPainter(self)
        colors = {'neutral': self.window.theme.canvas, 'dark': '#111111', 'light': '#EEEEEE', 'checker': '#FFFFFF'}
        painter.fillRect(self.rect(), QColor(colors[self.background]))
        if self.background == 'checker':
            painter.fillRect(self.rect(), _checker())
        if self.image.isNull():
            return
        bounds = self.artwork_rect()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not self.pixel)
        painter.drawImage(bounds, self.image)
        if self.region:
            x, y, w, h = (self.region[k] for k in ('x', 'y', 'width', 'height'))
            area = QRectF(bounds.x() + x * self.scale(), bounds.y() + y * self.scale(), w * self.scale(), h * self.scale())
            painter.setPen(QPen(QColor('#171717'), 3))
            painter.drawRect(area)
            painter.setPen(QPen(QColor('#F4F4F4'), 1))
            painter.drawRect(area)
        if self.hasFocus():
            painter.setPen(QPen(QColor(self.window.theme.focus), 2))
            painter.drawRect(self.rect().adjusted(1, 1, -2, -2))

    def wheelEvent(self, event):
        self.zoom_requested.emit(1 if event.angleDelta().y() > 0 else -1)
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.frame_requested.emit(-1 if key == Qt.Key.Key_Left else 1)
        elif key == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.play_requested.emit()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if self.image.isNull():
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.drag_origin = event.position()
        self.drag_shift = QPointF(self.shift)
        self.selecting = self.editable and event.button() == Qt.MouseButton.LeftButton and self.artwork_rect().contains(event.position())
        if not self.selecting:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.drag_origin is None:
            return
        if self.selecting:
            bounds = self.artwork_rect()
            first, last = sorted((self.drag_origin.x(), event.position().x())), sorted((self.drag_origin.y(), event.position().y()))
            x = self._axis(first, bounds.x(), self.image.width())
            y = self._axis(last, bounds.y(), self.image.height())
            self.region = dict(x=x[0], y=y[0], width=max(1, x[1] - x[0]), height=max(1, y[1] - y[0]))
        else:
            diff = event.position() - self.drag_origin
            bounds = self.artwork_rect()
            if not bounds.isEmpty():
                self.shift = QPointF(self.drag_shift.x() + diff.x() / bounds.width(), self.drag_shift.y() + diff.y() / bounds.height())
                self.pan_changed.emit(self.shift.x(), self.shift.y())
        self.update()

    def _axis(self, positions, offset, limit):
        return (max(0, min(limit - 1, math.floor((positions[0] - offset) / self.scale()))),
                min(limit, math.ceil((positions[1] - offset) / self.scale())))

    def mouseReleaseEvent(self, _event):
        if self.selecting and self.region:
            self.region_selected.emit(dict(self.region))
        self.drag_origin = None
        self.selecting = False
        self.unsetCursor()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.window_fit_changed()

    def window_fit_changed(self):
        pass


def _checker():
    from PySide6.QtGui import QBrush
    tile = QPixmap(18, 18)
    tile.fill(QColor('#FFFFFF'))
    painter = QPainter(tile)
    painter.fillRect(0, 0, 9, 9, QColor('#C7C8CA'))
    painter.fillRect(9, 9, 9, 9, QColor('#C7C8CA'))
    painter.end()
    return QBrush(tile)


class Pane(QWidget):
    def __init__(self, review, version, side):
        super().__init__()
        self.review, self.window, self.version, self.side = review, review.window, version, side
        self.files = {v['name']: v['url'] for v in version.get('files', [])}
        self.manifest = version.get('manifest') or {}
        self.clips = self.manifest.get('native_clips') or self.manifest.get('clips') or []
        self.frames, self.bounds = [], []
        self.index = 0
        self.image_url = None
        self.film_loaded = set()
        self.clock = QElapsedTimer()
        self.timer = QTimer(self, interval=15)
        self.timer.timeout.connect(self.tick)
        layout = column(self, gap=0)
        metadata = QWidget()
        head = row(metadata, margins=(11, 0, 12, 0))
        metadata.setFixedHeight(37)
        self.title = text('', weight='small')
        head.addWidget(self.title, 1)
        if review.asset['adoption'].get('version_id') == version['id']:
            head.addWidget(text('✓ 已采用', tone='ready', weight='small'))
        elif side == 'B' and (version.get('work_id') or version.get('parent_id')):
            head.addWidget(text('○ 待复核', tone='warning', weight='small'))
        layout.addWidget(metadata)
        self.surface = QStackedWidget()
        self.canvas = Viewport(self.window, f'canvas-{side}', side == 'B')
        self.canvas.pixel = bool(self.manifest.get('pixel'))
        self.canvas.window_fit_changed = review.fit_later
        self.surface.addWidget(self.canvas)
        layout.addWidget(self.surface, 1)
        self.canvas.pan_changed.connect(lambda x, y: review.pan(self, x, y))
        self.canvas.zoom_requested.connect(lambda direction: review.nudge_zoom(direction))
        self.canvas.region_selected.connect(review.set_region)
        self.canvas.frame_requested.connect(lambda direction: self.seek(self.index + direction))
        self.canvas.play_requested.connect(self.toggle)

        self.controls = QWidget()
        tools = column(self.controls, gap=2, margins=(4, 3, 4, 4))
        play_row = row(margins=(3, 0, 5, 0))
        self.clip = QComboBox()
        self.clip.setAccessibleName('动作与方向')
        self.clip.setMaximumWidth(165)
        if self.clips:
            if self.manifest.get('frames'):
                self.clip.addItem('全幅原始帧', '')
            for clip in self.clips:
                self.clip.addItem(clip.get('name') or ' · '.join(filter(None, (clip.get('action'), clip.get('direction')))) or clip['id'], clip['id'])
            self.clip.currentIndexChanged.connect(self.load_clip)
            play_row.addWidget(self.clip)
        play_row.addWidget(button('‹', lambda: self.seek(self.index - 1), variant='icon', tip='上一帧'))
        self.play = button('播放', self.toggle, symbol='play', name=f'play-{side}')
        play_row.addWidget(self.play)
        play_row.addWidget(button('›', lambda: self.seek(self.index + 1), variant='icon', tip='下一帧'))
        play_row.addStretch()
        self.position = text('', tone='muted', weight='small')
        play_row.addWidget(self.position)
        tools.addLayout(play_row)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setObjectName(f'frames-{side}')
        self.slider.setAccessibleName('序列帧')
        self.slider.valueChanged.connect(self.seek)
        tools.addWidget(self.slider)
        self.film = QListWidget()
        self.film.setObjectName(f'film-{side}')
        self.film.setAccessibleName('逐帧缩略图')
        self.film.setViewMode(QListView.ViewMode.IconMode)
        self.film.setFlow(QListView.Flow.LeftToRight)
        self.film.setWrapping(False)
        self.film.setMovement(QListView.Movement.Static)
        self.film.setGridSize(QSize(56, 61))
        self.film.setIconSize(QSize(47, 36))
        self.film.setFixedHeight(70)
        self.film.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.film.setHorizontalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.film.setStyleSheet('QListView::item { border-radius: 7px; margin: 2px; } '
                                'QListView::item:selected { border: 1px solid palette(text); background: palette(highlight); color: palette(text); }')
        self.film.currentRowChanged.connect(self.seek)
        self.film.horizontalScrollBar().valueChanged.connect(lambda _: self.load_visible())
        tools.addWidget(self.film)
        self.event_label = text('', tone='muted', weight='small')
        tools.addWidget(self.event_label)
        layout.addWidget(self.controls)
        self.video = next((url for file, url in self.files.items() if file.lower().endswith(('.mp4', '.webm'))), None) if version.get('media_kind') == 'video' else None
        if self.video:
            layout.addWidget(button('打开视频播放器', self.open_video, symbol='play'))
        self.load_clip()

    def set_title(self, dual):
        self.title.setText(f'{self.side}   {version_name(self.review.asset, self.version)}' if dual else version_name(self.review.asset, self.version))

    def load_clip(self):
        self.stop()
        chosen = next((c for c in self.clips if c['id'] == self.clip.currentData()), None)
        self.clip_data = chosen or self.manifest
        self.frames = self.clip_data.get('frames') or []
        self.bounds = list(accumulate(int(frame['duration_ms']) for frame in self.frames))
        self.events = {event['frame']: event['name'] for event in self.clip_data.get('events', [])}
        self.controls.setVisible(bool(self.frames))
        self.film.blockSignals(True)
        self.film.clear()
        self.film_loaded.clear()
        for i, frame in enumerate(self.frames):
            item = QListWidgetItem(f'{i + 1:02}' + (' ·' if i in self.events else ''))
            start = self.bounds[i - 1] if i else 0
            item.setToolTip(f'第 {i + 1} 帧 · {start} ms · 持续 {frame["duration_ms"]} ms')
            self.film.addItem(item)
        self.film.blockSignals(False)
        self.slider.setMaximum(max(0, len(self.frames) - 1))
        key = f'frames/{self.version["id"]}/{self.clip.currentData() or "all"}'
        self.frame_pref = key
        self.show_frame(self.window.settings.value(key, 0, int))
        QTimer.singleShot(0, self.load_visible)

    def load_visible(self):
        if not self.frames:
            return
        first = max(0, self.film.horizontalScrollBar().value() // 56 - 1)
        count = max(8, self.film.viewport().width() // 56 + 3)
        for i in range(first, min(len(self.frames), first + count)):
            file = self.frames[i]['file']
            if i in self.film_loaded or file not in self.files:
                continue
            self.film_loaded.add(i)
            clip, url = self.clip.currentData(), self.files[file]

            def assign(image, index=i, captured=clip):
                if not image.isNull() and captured == self.clip.currentData() and (item := self.film.item(index)):
                    thumb = image.scaled(47, 36, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.FastTransformation if self.canvas.pixel else Qt.TransformationMode.SmoothTransformation)
                    item.setIcon(QIcon(QPixmap.fromImage(thumb)))

            self.window.images.get(url, assign, self)

    def show_frame(self, index):
        self.index = max(0, min(index, len(self.frames) - 1))
        url = self.files.get(self.frames[self.index]['file']) if self.frames else None
        url = url or self.version['media_url']
        if url != self.image_url:
            self.image_url = url

            def assign(image):
                if self.image_url == url:
                    self.canvas.image = image
                    self.canvas.update()
                    self.review.fit_later()

            self.window.images.get(url, assign, self)
        if not self.frames:
            return
        elapsed = self.bounds[self.index - 1] if self.index else 0
        loop = self.clip_data.get('playback') == 'loop'
        self.position.setText(f'{self.index + 1} / {len(self.frames)} 帧  ·  {elapsed} / {self.bounds[-1]} ms  ·  ' + ('循环' if loop else '单次'))
        anchor = self.frames[self.index].get('anchor') or self.clip_data.get('anchor')
        remarks = [f'事件 {self.events[self.index]}'] if self.index in self.events else []
        if anchor:
            remarks.append('锚点 ' + ', '.join(map(str, anchor)))
        self.event_label.setText('  ·  '.join(remarks))
        self.event_label.setVisible(bool(remarks))
        self.slider.blockSignals(True)
        self.slider.setValue(self.index)
        self.slider.blockSignals(False)
        self.film.blockSignals(True)
        self.film.setCurrentRow(self.index)
        if item := self.film.currentItem():
            self.film.scrollToItem(item)
        self.film.blockSignals(False)

    def seek(self, index):
        if index < 0 and not self.frames:
            return
        self.stop()
        self.show_frame(index)
        self.window.settings.setValue(self.frame_pref, self.index)

    def toggle(self):
        if self.timer.isActive():
            self.stop()
        elif self.frames:
            self.start()

    def start(self, reset=False):
        if not self.frames:
            return
        if reset or self.index == len(self.frames) - 1:
            self.show_frame(0)
        self.start_ms = self.bounds[self.index - 1] if self.index else 0
        self.clock.restart()
        self.timer.start()
        self.play.setText('暂停')

    def stop(self):
        self.timer.stop()
        self.play.setText('播放')

    def tick(self):
        now, total = self.clock.elapsed() + self.start_ms, self.bounds[-1]
        loop = self.clip_data.get('playback') == 'loop'
        if now >= total and not loop:
            self.seek(len(self.frames) - 1)
            return
        frame = bisect_right(self.bounds, now % total)
        if frame != self.index:
            self.show_frame(frame)

    def open_video(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget
        if self.surface.count() > 1:
            self.player.play()
            return
        cache = TemporaryDirectory(prefix='art-workbench-video-')
        path = Path(cache.name) / ('video.webm' if self.video.endswith('.webm') else 'video.mp4')
        def ready(_):
            self.video_cache = cache
            self.destroyed.connect(lambda: cache.cleanup())
            self.player = QMediaPlayer(self)
            audio = QAudioOutput(self.player)
            audio.setMuted(True)
            self.player.setAudioOutput(audio)
            video = QVideoWidget()
            self.surface.addWidget(video)
            self.surface.setCurrentWidget(video)
            self.player.setVideoOutput(video)
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            self.player.errorOccurred.connect(lambda _error, message: self.window.notice(message))
            self.player.play()
        self.window.job(lambda: self.window.client.download(self.video, path), ready, self)


class Review(QWidget):
    def __init__(self, window, asset, version, baseline=None):
        super().__init__()
        self.setObjectName('review')
        self.window, self.asset, self.version = window, asset, version
        self.region = None
        self.frame_start = None
        self.notes = []
        self.panes = []
        self.pref = 'review/' + asset['id']
        self.sources = [v for v in asset['versions'] if v['id'] != version['id']]
        adopted = asset['adoption'].get('version_id')
        fallback = version.get('parent_id') or (adopted if adopted != version['id'] else None)
        self.baseline = baseline if baseline is not None else window.settings.value(self.pref + '/' + version['id'] + '/baseline', fallback or '', str)
        base = column(self, margins=(23, 14, 23, 16), gap=9)
        title = row()
        title.addWidget(text(display_title(asset, version), weight='title', wrap=True), 1)
        self.panel_button = button('专注审阅', self.toggle_inspector, symbol='right', variant='outline', name='focus-review')
        title.addWidget(self.panel_button)
        base.addLayout(title)
        base.addWidget(text(f'{version_kind(version)}  ·  {version["width"]} × {version["height"]}', tone='muted', weight='small'))
        toolbar = row(gap=7)
        self.compare = button('并排', self.toggle_compare, symbol='compare', name='compare-versions')
        self.compare.setCheckable(True)
        self.compare.setEnabled(bool(self.sources))
        toolbar.addWidget(self.compare)
        self.baseline_picker = QComboBox()
        self.baseline_picker.setAccessibleName('比较基准')
        self.baseline_picker.setObjectName('review-baseline')
        self.baseline_picker.addItem('单幅', '')
        for source in self.sources:
            self.baseline_picker.addItem(version_name(asset, source), source['id'])
        self.baseline_picker.setCurrentIndex(max(0, self.baseline_picker.findData(self.baseline)))
        self.baseline_picker.setMaximumWidth(260)
        self.baseline_picker.currentIndexChanged.connect(self.set_baseline)
        if self.sources:
            toolbar.addWidget(self.baseline_picker)
        self.start_both = button('', self.play_all, variant='icon', symbol='play', tip='同时起播')
        self.stop_both = button('', self.stop_all, variant='icon', symbol='pause', tip='暂停两版')
        toolbar.addWidget(self.start_both)
        toolbar.addWidget(self.stop_both)
        toolbar.addStretch()
        self.zoom = QComboBox()
        self.zoom.setAccessibleName('画布缩放')
        self.zoom.addItem('适合窗口', None)
        for factor in (.25, .5, 1., 2., 4., 8.):
            self.zoom.addItem(f'{factor * 100:.0f}%', factor)
        self.zoom.setCurrentIndex(window.settings.value(self.pref + '/zoom', 0, int))
        self.zoom.currentIndexChanged.connect(self.sync_view)
        toolbar.addWidget(self.zoom)
        self.background = QComboBox()
        self.background.setAccessibleName('画布底色')
        for label, value in (('中性灰', 'neutral'), ('棋盘格', 'checker'), ('固定浅底', 'light'), ('固定深底', 'dark')):
            self.background.addItem(label, value)
        self.background.setCurrentIndex(max(0, self.background.findData(window.settings.value(self.pref + '/background', 'neutral', str))))
        self.background.currentIndexChanged.connect(self.sync_view)
        toolbar.addWidget(self.background)
        toolbar.addWidget(button('', self.reset_view, variant='icon', symbol='crop', tip='适合并居中'))
        base.addLayout(toolbar)
        body = row(gap=0)
        base.addLayout(body, 1)
        self.canvas_split = QSplitter(Qt.Orientation.Horizontal)
        self.canvas_split.setHandleWidth(1)
        self.canvas_split.setChildrenCollapsible(False)
        body.addWidget(self.canvas_split, 1, Qt.AlignmentFlag.AlignTop)
        self.inspector = QWidget()
        self.inspector.setObjectName('inspector')
        self.inspector.setFixedWidth(264)
        self.inspector_layout = column(self.inspector, gap=0, margins=(10, 0, 0, 0))
        body.addWidget(self.inspector)
        self.rebuild_panes()
        self.show_inspector('versions')

    def rebuild_panes(self):
        for pane in self.panes:
            pane.stop()
            pane.hide()
            pane.setParent(None)
            pane.deleteLater()
        source = next((v for v in self.sources if v['id'] == self.baseline), None)
        self.panes = ([Pane(self, source, 'A')] if source else []) + [Pane(self, self.version, 'B')]
        for pane in self.panes:
            pane.set_title(bool(source))
            self.canvas_split.addWidget(pane)
            self.canvas_split.setStretchFactor(self.canvas_split.indexOf(pane), 1)
        self.compare.setChecked(bool(source))
        self.canvas_split.setSizes([1000] * len(self.panes))
        both_play = len(self.panes) == 2 and all(pane.frames for pane in self.panes)
        self.start_both.setVisible(both_play)
        self.stop_both.setVisible(both_play)
        self.sync_view()

    def toggle_compare(self):
        index = 0 if self.baseline else max(1, self.baseline_picker.findData(self.version.get('parent_id')))
        self.baseline_picker.setCurrentIndex(index)

    def set_baseline(self):
        self.baseline = self.baseline_picker.currentData() or ''
        self.window.settings.setValue(self.pref + '/' + self.version['id'] + '/baseline', self.baseline)
        self.rebuild_panes()

    def sync_view(self):
        zoom, background = self.zoom.currentData(), self.background.currentData() or 'neutral'
        self.window.settings.setValue(self.pref + '/zoom', self.zoom.currentIndex())
        self.window.settings.setValue(self.pref + '/background', background)
        for pane in self.panes:
            pane.canvas.zoom = zoom
            pane.canvas.background = background
            pane.canvas.update()
        self.fit_later()

    def fit_later(self):
        QTimer.singleShot(0, self, self.fit)

    def fit(self):
        if not self.panes:
            return
        animated = any(p.frames or p.video for p in self.panes)
        usable = max(280, self.height() - 120)
        panel = max(1, self.canvas_split.width() // len(self.panes))
        ratios = [p.version['height'] / max(1, p.version['width']) for p in self.panes]
        canvas_height = min(usable, max(305, round(panel * min(max(ratios), 1.15) + 55)))
        if animated:
            canvas_height = usable
        if self.canvas_split.height() != canvas_height:
            self.canvas_split.setFixedHeight(canvas_height)
        for pane in self.panes:
            pane.canvas.shared_fit = None
        scale = min((p.canvas.fit() for p in self.panes if not p.canvas.image.isNull()), default=1)
        for pane in self.panes:
            pane.canvas.shared_fit = scale
            pane.canvas.update()

    def pan(self, origin, x, y):
        for pane in self.panes:
            if pane is not origin:
                pane.canvas.shift = QPointF(x, y)
                pane.canvas.update()

    def reset_view(self):
        self.zoom.setCurrentIndex(0)
        self.pan(None, 0, 0)

    def nudge_zoom(self, direction):
        if self.zoom.currentIndex() == 0:
            index = next((i for i in range(1, self.zoom.count()) if self.zoom.itemData(i) > self.panes[-1].canvas.fit()), self.zoom.count() - 1)
            self.zoom.setCurrentIndex(max(1, index - (direction < 0)))
        else:
            self.zoom.setCurrentIndex(max(0, min(self.zoom.count() - 1, self.zoom.currentIndex() + direction)))

    def toggle_inspector(self):
        visible = not self.inspector.isVisible()
        self.inspector.setVisible(visible)
        self.panel_button.setText('专注审阅' if visible else '显示版本栏')
        self.fit_later()

    def play_all(self):
        for pane in self.panes:
            pane.start(reset=True)

    def stop_all(self):
        for pane in self.panes:
            pane.stop()

    def set_region(self, region):
        self.region = region

    def show_inspector(self, tab):
        clear(self.inspector_layout)
        tabs = row(gap=0)
        for key, label in [('versions', '版本'), ('notes', '批注'), ('files', '源文件')]:
            item = button(label, lambda key=key: self.show_inspector(key))
            item.setCheckable(True)
            item.setChecked(key == tab)
            tabs.addWidget(item)
        self.inspector_layout.addLayout(tabs)
        self.inspector_layout.addWidget(divider())
        details = QWidget()
        detail = column(details, margins=(3, 9, 4, 9), gap=7)
        self.inspector_layout.addWidget(scroll(details), 1)
        if tab == 'versions':
            for v in reversed(self.asset['versions']):
                line = row()
                thumb = ArtPreview(self.window, self.window.images.preview(v, 96), inset=3)
                thumb.setFixedSize(44, 34)
                line.addWidget(thumb)
                entry = button(version_name(self.asset, v), lambda v=v: self.window.review(self.asset['id'], v['id']), variant='nav')
                entry.setCheckable(True)
                entry.setChecked(v['id'] == self.version['id'])
                line.addWidget(entry, 1)
                detail.addLayout(line)
            detail.addWidget(divider())
            adopt = button('已采用当前版' if self.version['id'] == self.asset['adoption'].get('version_id') else '采用当前版本',
                           self.adopt, variant='primary', name='adopt-version')
            adopt.setEnabled(self.version['id'] != self.asset['adoption'].get('version_id'))
            detail.addWidget(adopt)
            detail.addWidget(button('导出交付包', self.export, symbol='download', variant='outline', name='export-version'))
            detail.addWidget(button('精修／拆帧', lambda: self.window.method(version=self.version, region=self.region), symbol='crop'))
            detail.addWidget(button('设为参考', lambda: self.window.add_reference(self.version), symbol='book'))
            detail.addWidget(button('记录评审', self.write_review))
        elif tab == 'notes':
            detail.addWidget(button('新增版本批注', self.write_note, symbol='plus', variant='outline', name='new-annotation'))
            self.note_list = column()
            detail.addLayout(self.note_list)
            self.window.job(lambda: self.window.client.read(f'/versions/{self.version["id"]}/annotations'), self.render_notes, details)
        else:
            detail.addWidget(text(f'{self.version["width"]} × {self.version["height"]}  ·  {self.version["id"][-8:]}', tone='muted', weight='small'))
            for file in self.version.get('files', []):
                if not file['name'].startswith(('frames/', 'clips/')):
                    detail.addWidget(button(file['name'], lambda file=file: self.window.save_download(file['url'], Path(file['name']).name), variant='nav', symbol='download'))
        detail.addStretch()

    def render_notes(self, data):
        self.notes = data.get('annotations', [])
        clear(self.note_list)
        for note in self.notes:
            entry = text(note['note'], wrap=True)
            self.note_list.addWidget(entry)
            tools = row()
            tools.addWidget(button('定位', lambda note=note: self.locate(note['location'])))
            tools.addWidget(button('交给 Agent', lambda note=note: self.window.handoff(self.version, [note['id']])))
            self.note_list.addLayout(tools)
            self.note_list.addWidget(divider())

    def locate(self, location):
        pane = self.panes[-1]
        if location['kind'] == 'region':
            pane.canvas.region = location
            pane.canvas.update()
        elif location['kind'] == 'frames':
            found = pane.clip.findData(location.get('clip_id') or '')
            if found >= 0:
                pane.clip.setCurrentIndex(found)
            pane.seek(location['first'] - 1)

    def write_note(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('新增版本批注')
        form = QFormLayout(dialog)
        fields = QComboBox()
        fields.addItem('整版', {'kind': 'version'})
        if self.region:
            fields.addItem('画布选区', {'kind': 'region', **self.region})
        pane = self.panes[-1]
        if pane.frames:
            fields.addItem(f'第 {pane.index + 1} 帧', {'kind': 'frames', 'clip_id': pane.clip.currentData() or None,
                                                            'first': pane.index + 1, 'last': pane.index + 1})
        caption = QPlainTextEdit()
        caption.setObjectName('annotation-text')
        form.addRow('位置', fields)
        form.addRow('批注', caption)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        controls.accepted.connect(dialog.accept)
        controls.rejected.connect(dialog.reject)
        form.addRow(controls)
        dialog.resize(390, 205)
        if dialog.exec() and caption.toPlainText().strip():
            body = {'note': caption.toPlainText().strip(), 'location': fields.currentData()}
            self.window.job(lambda: self.window.client.write(f'/versions/{self.version["id"]}/annotations', body),
                            lambda _: self.show_inspector('notes'), self)

    def write_review(self):
        outcomes = {'可采用': 'adoptable', '需修改': 'revise', '退回': 'reject'}
        verdict, ok = QInputDialog.getItem(self, '记录评审', '本版结论', list(outcomes), 0, False)
        if not ok:
            return
        note, ok = QInputDialog.getMultiLineText(self, '记录评审', '评审说明')
        if ok:
            self.window.job(lambda: self.window.client.write('/reviews', {'version_id': self.version['id'],
                'verdict': outcomes[verdict], 'note': note, 'region': self.region or {}}), lambda _: self.window.notice('已保存评审'), self)

    def adopt(self):
        asset, version = self.asset, self.version
        rev = asset['adoption']['adoption_rev']
        self.window.job(lambda: self.window.client.write(f'/assets/{asset["id"]}/adoption/default', {'version_id': version['id']},
                        method='PUT', headers={'If-Match': f'"adopt-{rev}"'}),
                        lambda _: self.window.reload(lambda: self.window.review(asset['id'], version['id'], self.baseline, history=False)), self)

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, '保存固定版本交付包', f'{self.asset["name"]}.zip', 'ZIP (*.zip)')
        if not path:
            return
        def save():
            result = self.window.client.write('/deliveries', {'project_id': self.window.project_id, 'version_id': self.version['id']})
            return self.window.client.download(result['download_url'], path)
        self.window.job(save, lambda _: self.window.notice('交付包已保存'), self)

    def hideEvent(self, event):
        self.stop_all()
        super().hideEvent(event)
