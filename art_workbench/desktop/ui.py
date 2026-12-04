"""Native widget primitives and the workbench's Slate and Gray theme."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)


@dataclass(frozen=True)
class Theme:
    shell: str
    sidebar: str
    main: str
    line: str
    text: str
    muted: str
    popover: str
    hover: str
    selected: str
    pressed: str
    focus: str
    canvas: str
    composer: str
    warning: str
    ready: str
    danger: str


LIGHT = Theme('#E8E8EC', '#F0F0F3', '#FCFCFC', '#E0E1E6', '#1C2024', '#60646C', '#FFFFFF',
              '#EAEAEA', '#D7D7D7', '#CACACA', '#646464', '#E8E8E8', '#F1F1F1', '#795520', '#36674D', '#9D383C')
DARK = Theme('#272A2D', '#212225', '#191919', '#363A3F', '#EDEEF0', '#B0B4BA', '#2A2A2A',
             '#303030', '#404040', '#4C4C4C', '#B4B4B4', '#313131', '#272727', '#E0BF8A', '#B0D0B9', '#F0A5A8')


def polish(widget, prop, value):
    widget.setProperty(prop, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def apply_theme(app: QApplication, theme: Theme):
    app.setStyle('Fusion')
    font = QFont('Microsoft YaHei UI')
    font.setPixelSize(14)
    app.setFont(font)
    palette = QPalette()
    for role, value in {
        'Window': theme.main, 'Base': theme.main, 'AlternateBase': theme.sidebar, 'WindowText': theme.text,
        'Text': theme.text, 'Button': theme.main, 'ButtonText': theme.text, 'Highlight': theme.selected,
        'HighlightedText': theme.text, 'PlaceholderText': theme.muted, 'ToolTipBase': theme.popover, 'ToolTipText': theme.text,
    }.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(value))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(theme.muted))
    app.setPalette(palette)
    app.setStyleSheet(f'''
        QWidget {{ color: {theme.text}; }}
        QMainWindow, QWidget#shell, QMenuBar {{ background: {theme.shell}; }}
        QMenuBar {{ min-height: 40px; max-height: 40px; padding-left: 8px; spacing: 3px; }}
        QMenuBar::item {{ padding: 5px 10px; margin: 4px 0; border-radius: 12px; background: transparent; font-size: 13px; }}
        QMenuBar::item:selected, QMenuBar::item:pressed {{ background: {theme.selected}; }}
        QMenu, QToolTip {{ background: {theme.popover}; border: 1px solid {theme.line}; border-radius: 12px; padding: 5px; color: {theme.text}; }}
        QMenu::item {{ min-width: 130px; padding: 6px 20px 6px 10px; border-radius: 8px; }}
        QMenu::item:selected {{ background: {theme.selected}; }}
        QMenu::item:disabled {{ color: {theme.muted}; }}
        QMenu::separator {{ height: 1px; margin: 5px 4px; background: {theme.line}; }}
        QFrame#workspace {{ background: {theme.main}; border-radius: 12px; border: 1px solid {theme.line}; }}
        QWidget#sidebar {{ background: {theme.sidebar}; border-right: 1px solid {theme.line}; border-top-left-radius: 11px; border-bottom-left-radius: 11px; }}
        QWidget#pageHeader {{ border-bottom: 1px solid {theme.line}; }}
        QWidget#inspector {{ border-left: 1px solid {theme.line}; }}
        QFrame#rule {{ background: {theme.line}; max-height: 1px; }}
        QWidget#bubble, QWidget#composer {{ background: {theme.composer}; border-radius: 12px; }}
        QWidget#outlined {{ border: 1px solid {theme.line}; border-radius: 12px; }}
        QLabel[tone="muted"] {{ color: {theme.muted}; }}
        QLabel[tone="warning"] {{ color: {theme.warning}; }}
        QLabel[tone="ready"] {{ color: {theme.ready}; }}
        QLabel[tone="error"] {{ color: {theme.danger}; }}
        QLabel[weight="title"] {{ font-size: 22px; font-weight: 700; }}
        QLabel[weight="section"] {{ font-size: 15px; font-weight: 650; }}
        QLabel[weight="small"] {{ font-size: 12px; }}
        QPushButton {{ min-height: 30px; padding: 0 9px; border: 1px solid transparent; border-radius: 12px; background: transparent; }}
        QPushButton:hover {{ background: {theme.hover}; }}
        QPushButton:checked, QPushButton:pressed {{ background: {theme.selected}; }}
        QPushButton:checked:hover {{ background: {theme.pressed}; }}
        QPushButton:focus {{ border: 2px solid {theme.focus}; padding: 0 8px; }}
        QPushButton:disabled {{ color: {theme.muted}; }}
        QPushButton[variant="outline"] {{ border: 1px solid {theme.line}; }}
        QPushButton[variant="outline"]:focus {{ border: 2px solid {theme.focus}; }}
        QPushButton[variant="primary"] {{ background: {theme.text}; color: {theme.main}; font-weight: 600; }}
        QPushButton[variant="primary"]:hover {{ background: {theme.muted}; }}
        QPushButton[variant="primary"]:disabled {{ background: {theme.hover}; color: {theme.muted}; }}
        QPushButton[variant="nav"] {{ text-align: left; min-height: 31px; padding-left: 9px; }}
        QPushButton[variant="icon"] {{ padding: 0; }}
        QPushButton[variant="icon"]:focus {{ padding: 0; }}
        QPushButton::menu-indicator {{ image: none; width: 0; }}
        QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {{ background: {theme.main}; border: 1px solid {theme.line}; border-radius: 12px; padding: 4px 8px; selection-background-color: {theme.selected}; }}
        QLineEdit, QComboBox, QSpinBox {{ min-height: 22px; }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border-color: {theme.focus}; }}
        QComboBox::drop-down {{ width: 19px; border: none; }}
        QComboBox QAbstractItemView {{ selection-background-color: {theme.selected}; border: 1px solid {theme.line}; padding: 3px; }}
        QScrollArea, QListView, QTreeView, QTableView, QTextBrowser {{ background: transparent; border: 0; }}
        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
        QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
        QScrollBar::handle {{ background: {theme.selected}; border-radius: 3px; min-height: 23px; min-width: 23px; }}
        QScrollBar::handle:hover {{ background: {theme.muted}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
        QHeaderView::section {{ background: {theme.sidebar}; color: {theme.muted}; border: none; padding: 6px 9px; }}
        QSplitter::handle {{ background: {theme.line}; }}
        QSlider::groove:horizontal {{ height: 3px; background: {theme.line}; border-radius: 1px; }}
        QSlider::handle:horizontal {{ width: 10px; background: {theme.text}; border-radius: 5px; margin: -4px 0; }}
        QStatusBar {{ background: {theme.shell}; color: {theme.muted}; font-size: 12px; }}
    ''')


PATHS = {
    'brand': '<rect x="3" y="3" width="18" height="18" rx="4"/><path d="M7 16l4-5 3 3 2-2 2 4M15 8h.01"/>',
    'folder': '<path d="M3 6h6l2 2h10v11H3z"/>',
    'chat': '<path d="M4 4h16v12H9l-5 4zM8 9h8M8 12h5"/>',
    'images': '<rect x="5" y="4" width="15" height="14" rx="2"/><path d="m6 15 4-4 3 3 2-2 4 4M3 7v13h14M14.5 8h.01"/>',
    'book': '<path d="M12 6c-3-2-6-2-9-1v14c3-1 6-1 9 1 3-2 6-2 9-1V5c-3-1-6-1-9 1zM12 6v14"/>',
    'work': '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M9 5V3h6v2m-7 8 3 3 5-6"/>',
    'pipeline': '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="7" r="2"/><path d="M6 7v10m0-5c9 0 12-1 12-3"/>',
    'settings': '<circle cx="12" cy="12" r="3"/><path d="m10 3-.7 2.1L7.5 6 5.2 5.8 3.4 9l1.3 1.8v2.4L3.4 15l1.8 3.2 2.3-.2 1.8.9.7 2.1h4l.7-2.1 1.8-.9 2.3.2 1.8-3.2-1.3-1.8v-2.4L20.6 9l-1.8-3.2-2.3.2-1.8-.9L14 3z"/>',
    'plus': '<path d="M12 5v14M5 12h14"/>',
    'search': '<circle cx="10.5" cy="10.5" r="5.5"/><path d="m15 15 5 5"/>',
    'back': '<path d="m12 5-7 7 7 7M5 12h14"/>',
    'forward': '<path d="m12 5 7 7-7 7m7-7H5"/>',
    'arrow': '<path d="m9 6 6 6-6 6"/>',
    'down': '<path d="m6 9 6 6 6-6"/>',
    'moon': '<path d="M20 15A8 8 0 0 1 9 4 8.5 8.5 0 1 0 20 15Z"/>',
    'sun': '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19m0-14-1.5 1.5m-11 11L5 19"/>',
    'right': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/>',
    'left': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    'compare': '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M12 5v14"/>',
    'check': '<path d="m5 12 4 4L19 6"/>',
    'layers': '<path d="m3 8 9-5 9 5-9 5zM3 12l9 5 9-5M3 16l9 5 9-5"/>',
    'download': '<path d="M12 3v13m-4-4 4 4 4-4M4 17v4h16v-4"/>',
    'upload': '<path d="M12 16V3m-4 4 4-4 4 4M4 17v4h16v-4"/>',
    'play': '<path d="m8 5 11 7-11 7z"/>',
    'pause': '<path d="M9 5v14m6-14v14"/>',
    'stop': '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    'grid': '<rect x="4" y="4" width="6" height="6" rx="1"/><rect x="14" y="4" width="6" height="6" rx="1"/><rect x="4" y="14" width="6" height="6" rx="1"/><rect x="14" y="14" width="6" height="6" rx="1"/>',
    'list': '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>',
    'crop': '<path d="M6 3v15h15M3 6h15v15"/>',
    'close': '<path d="m6 6 12 12M18 6 6 18"/>',
}


def icon(name, color, size=17):
    if name not in PATHS:
        return QIcon()
    markup = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
              f'stroke="{color}" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">{PATHS[name]}</svg>')
    renderer = QSvgRenderer(QByteArray(markup.encode()))
    result = QIcon()
    for dpr in (1, 2, 3):
        pixmap = QPixmap(size * dpr, size * dpr)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        pixmap.setDevicePixelRatio(dpr)
        result.addPixmap(pixmap)
    return result


def button(text, action=None, *, variant='ghost', symbol=None, color=None, tip=None, name=None):
    widget = QPushButton(text)
    widget.setProperty('variant', variant)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setAutoDefault(False)
    if tip:
        widget.setToolTip(tip)
        widget.setAccessibleName(tip)
    if name:
        widget.setObjectName(name)
    if symbol:
        widget.setIcon(icon(symbol, color or QApplication.palette().color(QPalette.ColorRole.ButtonText).name()))
        widget.setIconSize(QSize(17, 17))
    if variant == 'icon':
        widget.setFixedSize(34, 34)
    if action:
        widget.clicked.connect(lambda: action())
    return widget


def text(value='', *, tone='', weight='', wrap=False):
    widget = QLabel(str(value))
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setProperty('tone', tone)
    widget.setProperty('weight', weight)
    widget.setWordWrap(wrap)
    return widget


def search(placeholder):
    widget = QLineEdit()
    widget.setPlaceholderText(placeholder)
    widget.setAccessibleName(placeholder)
    widget.setClearButtonEnabled(True)
    return widget


def row(parent=None, *, gap=7, margins=(0, 0, 0, 0)):
    layout = QHBoxLayout(parent)
    layout.setContentsMargins(*margins)
    layout.setSpacing(gap)
    return layout


def column(parent=None, *, gap=8, margins=(0, 0, 0, 0)):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(*margins)
    layout.setSpacing(gap)
    return layout


def divider():
    rule = QFrame()
    rule.setObjectName('rule')
    rule.setFixedHeight(1)
    return rule


def scroll(content):
    widget = QScrollArea()
    widget.setWidgetResizable(True)
    widget.setWidget(content)
    widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    content.setAutoFillBackground(False)
    widget.viewport().setAutoFillBackground(False)
    return widget


def clear(layout):
    while item := layout.takeAt(0):
        if child := item.widget():
            child.hide()
            child.deleteLater()
        elif nested := item.layout():
            clear(nested)
            nested.deleteLater()


def display_title(asset, version=None):
    if version and version.get('title') and version['title'] != asset['name']:
        return version['title']
    return asset.get('group_name') or asset['name']


def preferred(asset):
    versions = asset['versions']
    adopted = asset['adoption'].get('version_id')
    return next((v for v in versions if v['id'] == adopted), versions[-1])


def version_name(asset, version):
    index = next((i for i, v in enumerate(asset['versions'], 1) if v['id'] == version['id']), 0)
    return display_title(asset, version) if version.get('title') != asset['name'] and version.get('title') else (
        f'候选 {index}' if version.get('parent_id') or version.get('work_id') else '原图')


def version_kind(version):
    data = version.get('manifest') or {}
    if version.get('media_kind') == 'video':
        return '视频'
    if data.get('frames') or data.get('clips') or data.get('native_clips'):
        return '动画序列'
    return {'terrain': '地图与地形', 'effect': '特效', 'ui': '界面素材', 'source-package': '可编辑源文件'}.get(version.get('media_kind'), '静态图像')


class ArtPreview(QWidget):
    def __init__(self, window, url=None, *, inset=10):
        super().__init__()
        self.window, self.inset = window, inset
        self.image = QImage()
        self.url = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        if url:
            self.load(url)

    def load(self, url):
        self.url = url
        self.image = QImage()
        self.update()

        def assign(image):
            if self.url == url:
                self.image = image
                self.update()

        self.window.images.get(url, assign, self)

    def set_image(self, image):
        self.image = image
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.window.theme.canvas))
        painter.drawRoundedRect(QRectF(self.rect()), 10, 10)
        if not self.image.isNull():
            bounds = self.rect().adjusted(self.inset, self.inset, -self.inset, -self.inset)
            size = self.image.size().scaled(bounds.size(), Qt.AspectRatioMode.KeepAspectRatio)
            geom = QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2, size.width(), size.height())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, min(self.image.width(), self.image.height()) >= 96)
            painter.drawImage(geom, self.image)
