"""Toolbar and panel icons, drawn with QPainter so the editor needs no image files.

icon('brush') returns a cached QIcon. Each painter draws on a 32x32 canvas, and Qt scales it.
A few icons are emoji ('fill' 🪣, 'skull' 💀), drawn with the system's colour emoji font; without
one, they fall back to a drawing. emoji_pixmap() gives the same emoji for drawing on the map.
"""
from __future__ import annotations

from functools import lru_cache
from math import cos, pi, sin

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

FG = QColor('#d7dae0')
ACCENT = QColor('#4fc3f7')
RED = QColor('#ff5252')

SKULL = '💀'
BUCKET = '🪣'
_EMOJI_FAMILIES = ('Noto Color Emoji', 'Apple Color Emoji', 'Segoe UI Emoji', 'Twemoji', 'EmojiOne Color', 'JoyPixels')


@lru_cache(maxsize=None)
def emoji_family() -> str | None:
    """The colour emoji font to draw with, or None if the system has none."""
    families = set(QFontDatabase().families())
    return next((f for f in _EMOJI_FAMILIES if f in families), None)


@lru_cache(maxsize=None)
def _emoji_image(text: str) -> QImage | None:
    """`text` drawn large with the emoji font, cropped to the glyph itself (fonts leave room around it,
    and not the same on every side). None without an emoji font."""
    family = emoji_family()
    if family is None:
        return None
    size = 160
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    font = QFont(family)
    font.setPixelSize(100)
    p.setFont(font)
    p.setPen(FG)
    p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, text)
    p.end()
    bits = img.constBits()
    bits.setsize(img.byteCount())
    data, stride = bytes(bits), img.bytesPerLine()
    rows = [y for y in range(size) if any(data[y * stride + 3:y * stride + size * 4:4])]   # alpha bytes
    cols = [x for x in range(size) if any(data[y * stride + x * 4 + 3] for y in rows)] if rows else []
    if not cols:
        return None
    return img.copy(cols[0], rows[0], cols[-1] - cols[0] + 1, rows[-1] - rows[0] + 1)


@lru_cache(maxsize=256)
def emoji_pixmap(text: str, size: int) -> QPixmap:
    """`text` (one emoji) filling a size x size square, centred, transparent around it. Without an emoji
    font, a drawing of it. Cached: the map draws many."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    img = _emoji_image(text)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    if img is not None:
        img = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p.drawImage((size - img.width()) // 2, (size - img.height()) // 2, img)
    else:
        p.scale(size / 32, size / 32)
        _EMOJI_FALLBACKS.get(text, _star)(p)
    p.end()
    return pm


def _emoji(text: str):
    """A painter for the 32x32 icon canvas that draws an emoji, as big as the other icons."""
    def paint(p):
        rect = QRectF(3, 3, 26, 26)
        pm = emoji_pixmap(text, max(1, round(rect.width() * p.transform().m11())))   # at the icon's real size
        p.drawPixmap(rect, pm, QRectF(pm.rect()))
    return paint


def _pen(width: float = 2.4, color: QColor = FG) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _poly(*points) -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in points])


def _select(p):
    p.setPen(_pen(1.8)); p.setBrush(FG)
    p.drawPolygon(_poly((9, 4), (9, 25), (14, 20), (18, 28), (22, 26), (18, 18), (25, 18)))


def _brush(p):
    p.translate(16, 16); p.rotate(45)
    p.setPen(Qt.NoPen); p.setBrush(FG); p.drawRoundedRect(QRectF(-4, -14, 8, 18), 1.5, 1.5)
    p.setBrush(ACCENT); p.drawPolygon(_poly((-4, 5), (4, 5), (0, 13)))


def _eraser(p):
    p.translate(16, 17); p.rotate(-40)
    p.setPen(_pen(1.6)); p.setBrush(QColor('#f48fb1')); p.drawRoundedRect(QRectF(-12, -6, 12, 12), 2, 2)
    p.setBrush(FG); p.drawRoundedRect(QRectF(0, -6, 12, 12), 2, 2)


def _fill(p):
    p.setPen(_pen(2)); p.setBrush(Qt.NoBrush)
    p.translate(14, 17); p.rotate(-25); p.drawRect(QRectF(-8, -8, 15, 15)); p.resetTransform()
    p.setPen(Qt.NoPen); p.setBrush(ACCENT)
    path = QPainterPath(); path.moveTo(26, 16); path.cubicTo(30, 23, 30, 27, 26, 27); path.cubicTo(22, 27, 22, 23, 26, 16)
    p.drawPath(path)


def _rect(p):
    p.setPen(_pen(2.2)); p.setBrush(QColor(79, 195, 247, 70)); p.drawRect(QRectF(6, 8, 20, 16))
    p.setPen(Qt.NoPen); p.setBrush(FG)
    for x, y in ((6, 8), (26, 8), (6, 24), (26, 24)):
        p.drawEllipse(QPointF(x, y), 2.6, 2.6)


def _point(p):
    path = QPainterPath(); path.moveTo(16, 29); path.cubicTo(5, 16, 7, 4, 16, 4); path.cubicTo(25, 4, 27, 16, 16, 29)
    p.setPen(_pen(1.8)); p.setBrush(QColor('#66bb6a')); p.drawPath(path)
    p.setBrush(QColor('#1e1f22')); p.drawEllipse(QPointF(16, 13), 3.6, 3.6)


def _picker(p):
    p.setPen(_pen(3)); p.drawLine(QPointF(7, 25), QPointF(19, 13))
    p.setPen(Qt.NoPen); p.setBrush(FG); p.drawEllipse(QPointF(22, 10), 5.5, 5.5)
    p.setBrush(ACCENT); p.drawEllipse(QPointF(6.5, 25.5), 2.5, 2.5)


def _eye(p, off=False):
    path = QPainterPath(); path.moveTo(3, 16); path.quadTo(16, 3, 29, 16); path.quadTo(16, 29, 3, 16)
    p.setPen(_pen(2)); p.setBrush(Qt.NoBrush); p.drawPath(path)
    p.setBrush(FG); p.drawEllipse(QPointF(16, 16), 4, 4)
    if off:
        p.setPen(_pen(2.6, RED)); p.drawLine(QPointF(6, 27), QPointF(26, 5))


def _lock(p, open_=False):
    p.setPen(_pen(2.4)); p.setBrush(Qt.NoBrush)
    shackle = QRectF(10, 5, 12, 14) if not open_ else QRectF(15, 3, 12, 14)
    p.drawArc(shackle, 0, 180 * 16)
    p.drawLine(QPointF(shackle.left(), 12), QPointF(shackle.left(), 15))
    if not open_:
        p.drawLine(QPointF(shackle.right(), 12), QPointF(shackle.right(), 15))
    p.setPen(Qt.NoPen); p.setBrush(FG if not open_ else QColor('#8d929a')); p.drawRoundedRect(QRectF(7, 14, 18, 14), 2, 2)


def _plus(p):
    p.setPen(_pen(3)); p.drawLine(QPointF(16, 7), QPointF(16, 25)); p.drawLine(QPointF(7, 16), QPointF(25, 16))


def _minus(p):
    p.setPen(_pen(3)); p.drawLine(QPointF(7, 16), QPointF(25, 16))


def _arrow(p, up=True):
    p.setPen(_pen(2.8)); p.setBrush(Qt.NoBrush)
    if up:
        p.drawPolyline(_poly((8, 18), (16, 9), (24, 18))); p.drawLine(QPointF(16, 10), QPointF(16, 26))
    else:
        p.drawPolyline(_poly((8, 14), (16, 23), (24, 14))); p.drawLine(QPointF(16, 6), QPointF(16, 22))


def _duplicate(p):
    p.setPen(_pen(2)); p.setBrush(QColor('#2b2d31'))
    p.drawRoundedRect(QRectF(5, 5, 15, 15), 2, 2); p.drawRoundedRect(QRectF(12, 12, 15, 15), 2, 2)


def _play(p):
    p.setPen(Qt.NoPen); p.setBrush(ACCENT); p.drawPolygon(_poly((9, 6), (26, 16), (9, 26)))


def _film(p):
    p.setPen(_pen(1.8)); p.setBrush(QColor('#2b2d31')); p.drawRoundedRect(QRectF(4, 6, 24, 20), 2, 2)
    p.setPen(Qt.NoPen); p.setBrush(FG)
    for x in (6, 11, 16, 21, 25):
        p.drawRect(QRectF(x - 1, 7.5, 2.5, 2.5)); p.drawRect(QRectF(x - 1, 22, 2.5, 2.5))
    p.setBrush(ACCENT); p.drawPolygon(_poly((13, 12), (20, 16), (13, 20)))


def _grid(p):
    p.setPen(_pen(1.6)); p.setBrush(Qt.NoBrush); p.drawRect(QRectF(5, 5, 22, 22))
    for v in (12.3, 19.6):
        p.drawLine(QPointF(v, 5), QPointF(v, 27)); p.drawLine(QPointF(5, v), QPointF(27, v))


def _markers(p):
    p.setPen(_pen(1.6)); p.setBrush(QColor('#3a3d43')); p.drawRect(QRectF(4, 7, 22, 20))
    p.setPen(Qt.NoPen); p.setBrush(QColor(0, 0, 0, 200)); p.drawRoundedRect(QRectF(16, 3, 13, 12), 2, 2)
    p.setBrush(ACCENT); p.drawPolygon(_poly((20, 5.5), (26, 9), (20, 12.5)))


def _layers(p, highlight=False):
    def sheet(y, color):
        p.setBrush(color); p.drawPolygon(_poly((16, y), (28, y + 6), (16, y + 12), (4, y + 6)))
    p.setPen(_pen(1.4))
    sheet(15, QColor('#5f636b')); sheet(10, QColor('#5f636b')); sheet(5, ACCENT if highlight else FG)


def _snap(p):
    p.setPen(_pen(1.2, QColor('#8d929a')))
    for v in (6, 16, 26):
        p.drawLine(QPointF(v, 4), QPointF(v, 28)); p.drawLine(QPointF(4, v), QPointF(28, v))
    p.setPen(Qt.NoPen); p.setBrush(ACCENT); p.drawEllipse(QPointF(16, 16), 4.5, 4.5)


def _layer_base(p):
    p.setPen(Qt.NoPen)
    for i, color in enumerate(('#a1887f', '#8d6e63', '#6d4c41')):
        p.setBrush(QColor(color)); p.drawRect(QRectF(5, 8 + i * 6, 22, 6))
    p.setBrush(QColor('#81c784')); p.drawRect(QRectF(5, 6, 22, 3))


def _layer_detail(p):
    """Ground with a flower and a rock on it."""
    p.setPen(Qt.NoPen)
    p.setBrush(QColor('#8d6e63')); p.drawRect(QRectF(5, 20, 22, 7))
    p.setBrush(QColor('#81c784')); p.drawRect(QRectF(5, 18, 22, 3))
    p.setBrush(QColor('#90a4ae')); p.drawEllipse(QRectF(17, 11, 10, 8))
    p.setBrush(QColor('#66bb6a')); p.drawRect(QRectF(9.2, 10, 1.6, 9))
    p.setBrush(QColor('#ffd54f'))
    for dx, dy in ((-2.6, 0), (2.6, 0), (0, -2.6), (0, 2.6)):
        p.drawEllipse(QPointF(10 + dx, 8 + dy), 2.1, 2.1)
    p.setBrush(QColor('#ff8a65')); p.drawEllipse(QPointF(10, 8), 1.6, 1.6)


def _layer_tiles(p):
    p.setPen(Qt.NoPen)
    for (x, y), c in zip(((5, 5), (17, 5), (5, 17), (17, 17)), ('#90a4ae', '#607d8b', '#607d8b', '#90a4ae')):
        p.setBrush(QColor(c)); p.drawRect(QRectF(x, y, 10, 10))


def _layer_objects(p):
    p.setPen(Qt.NoPen)
    p.setBrush(QColor('#4fc3f7')); p.drawEllipse(QPointF(10, 11), 5.5, 5.5)
    p.setBrush(QColor('#ffd54f')); p.drawPolygon(_poly((22, 5), (28, 16), (16, 16)))
    p.setBrush(QColor('#ba68c8')); p.drawRect(QRectF(9, 19, 15, 9))


def _layer_collision(p):
    p.setPen(_pen(2, RED)); p.setBrush(QColor(255, 82, 82, 60)); p.drawRect(QRectF(5, 5, 22, 22))
    p.setPen(_pen(1.6, RED))
    for i in range(-1, 3):
        p.drawLine(QPointF(5 + i * 8, 27), QPointF(13 + i * 8, 5))


def _new(p):
    path = QPainterPath(); path.moveTo(8, 4); path.lineTo(19, 4); path.lineTo(25, 10); path.lineTo(25, 28); path.lineTo(8, 28); path.closeSubpath()
    p.setPen(_pen(1.8)); p.setBrush(QColor('#2b2d31')); p.drawPath(path); p.drawPolyline(_poly((19, 4), (19, 10), (25, 10)))
    p.setPen(_pen(2.4, ACCENT)); p.drawLine(QPointF(16.5, 14), QPointF(16.5, 23)); p.drawLine(QPointF(12, 18.5), QPointF(21, 18.5))


def _open(p):
    p.setPen(_pen(1.8)); p.setBrush(QColor('#ffca28'))
    p.drawPolygon(_poly((4, 8), (12, 8), (15, 11), (27, 11), (27, 26), (4, 26)))
    p.setBrush(QColor('#ffe082')); p.drawPolygon(_poly((7, 15), (30, 15), (27, 26), (4, 26)))


def _save(p):
    p.setPen(_pen(1.8)); p.setBrush(ACCENT); p.drawRoundedRect(QRectF(5, 5, 22, 22), 2, 2)
    p.setPen(Qt.NoPen); p.setBrush(QColor('#eceff1')); p.drawRect(QRectF(10, 5, 12, 8))
    p.setBrush(QColor('#1e1f22')); p.drawRect(QRectF(10, 18, 12, 9))


def _undo(p, redo=False):
    if redo:
        p.translate(32, 0); p.scale(-1, 1)
    p.setPen(_pen(2.6)); p.setBrush(Qt.NoBrush)
    path = QPainterPath(); path.moveTo(9, 13); path.lineTo(20, 13); path.cubicTo(30, 13, 30, 27, 20, 27); path.lineTo(13, 27)
    p.drawPath(path); p.drawPolyline(_poly((14, 7), (8, 13), (14, 19)))


def _zoom(p, sign='+'):
    p.setPen(_pen(2.4)); p.setBrush(Qt.NoBrush); p.drawEllipse(QPointF(13, 13), 8, 8); p.drawLine(QPointF(19, 19), QPointF(27, 27))
    p.setPen(_pen(2.2)); p.drawLine(QPointF(9, 13), QPointF(17, 13))
    if sign == '+':
        p.drawLine(QPointF(13, 9), QPointF(13, 17))


def _fit(p):
    p.setPen(_pen(2.6)); p.setBrush(Qt.NoBrush)
    for x, y, dx, dy in ((5, 5, 1, 1), (27, 5, -1, 1), (5, 27, 1, -1), (27, 27, -1, -1)):
        p.drawPolyline(_poly((x, y + 7 * dy), (x, y), (x + 7 * dx, y)))
    p.setPen(Qt.NoPen); p.setBrush(QColor('#5f636b')); p.drawRect(QRectF(11, 11, 10, 10))


def _door(p):
    path = QPainterPath(); path.moveTo(8, 28); path.lineTo(8, 12); path.cubicTo(8, 3, 24, 3, 24, 12); path.lineTo(24, 28)
    path.closeSubpath()
    p.setPen(_pen(1.8)); p.setBrush(QColor('#8d6e63')); p.drawPath(path)
    p.drawLine(QPointF(4, 28.5), QPointF(28, 28.5))
    p.setPen(Qt.NoPen); p.setBrush(ACCENT); p.drawEllipse(QPointF(19.5, 18), 2.2, 2.2)


def _map(p):
    p.setPen(_pen(1.8)); p.setBrush(QColor('#3a3d43'))
    p.drawPolygon(_poly((4, 8), (12, 5), (20, 8), (28, 5), (28, 25), (20, 28), (12, 25), (4, 28)))
    p.drawLine(QPointF(12, 5), QPointF(12, 25)); p.drawLine(QPointF(20, 8), QPointF(20, 28))


def _world(p):
    """Four maps fitted together."""
    p.setPen(_pen(1.6))
    for x, y, color in ((4, 5, '#3a3d43'), (16, 5, '#2e5d4b'), (4, 17, '#2e5d4b'), (16, 17, '#3a3d43')):
        p.setBrush(QColor(color)); p.drawRect(QRectF(x, y, 12, 12))
    p.setPen(_pen(2.6, ACCENT)); p.drawLine(QPointF(16, 6), QPointF(16, 27))


def _neighbours(p):
    """A map with the maps around it, greyed out."""
    p.setPen(Qt.NoPen)
    p.setBrush(QColor('#4a4d55'))
    for x in (3, 12.5, 22):
        for y in (3, 12.5, 22):
            if (x, y) != (12.5, 12.5):
                p.drawRect(QRectF(x, y, 7, 7))
    p.setPen(_pen(1.8, ACCENT)); p.setBrush(QColor('#2e5d4b'))
    p.drawRect(QRectF(10.5, 10.5, 11, 11))


def _link(p):
    """Two linked doors."""
    p.setPen(_pen(2.4)); p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(3, 11, 14, 10), 5, 5)
    p.setPen(_pen(2.4, ACCENT))
    p.drawRoundedRect(QRectF(15, 11, 14, 10), 5, 5)


def _save_all(p):
    """Two disks."""
    for dx, dy in ((7, 0), (0, 7)):
        p.save(); p.translate(dx, dy); p.scale(0.78, 0.78); _save(p); p.restore()


def _star(p):
    p.setPen(Qt.NoPen); p.setBrush(ACCENT)
    pts = [(16 + (12 if i % 2 == 0 else 5) * cos(pi / 2 + i * pi / 5), 16 - (12 if i % 2 == 0 else 5) * sin(pi / 2 + i * pi / 5))
           for i in range(10)]
    p.drawPolygon(_poly(*pts))


def _skull(p):
    """Drawn skull, for systems without a colour emoji font."""
    p.setPen(_pen(1.6, QColor('#1e1f22'))); p.setBrush(QColor('#eceff1'))
    head = QPainterPath(); head.addEllipse(QRectF(5, 3, 22, 20)); head.addRoundedRect(QRectF(10, 18, 12, 10), 2, 2)
    p.drawPath(head.simplified())
    p.setPen(Qt.NoPen); p.setBrush(QColor('#1e1f22'))
    p.drawEllipse(QPointF(11.5, 13), 3.4, 3.8); p.drawEllipse(QPointF(20.5, 13), 3.4, 3.8)
    p.drawPolygon(_poly((16, 17), (14, 21), (18, 21)))
    p.setPen(_pen(1.4, QColor('#1e1f22')))
    for x in (14, 18):
        p.drawLine(QPointF(x, 24), QPointF(x, 28))


_EMOJI_FALLBACKS = {BUCKET: _fill, SKULL: _skull}

_PAINTERS = {
    'select': _select, 'brush': _brush, 'eraser': _eraser, 'fill': _emoji(BUCKET), 'skull': _emoji(SKULL),
    'rect': _rect, 'point': _point,
    'picker': _picker, 'eye': _eye, 'eye_off': lambda p: _eye(p, True), 'lock': _lock,
    'unlock': lambda p: _lock(p, True), 'add': _plus, 'remove': _minus, 'up': lambda p: _arrow(p, True),
    'down': lambda p: _arrow(p, False), 'duplicate': _duplicate, 'play': _play, 'film': _film, 'grid': _grid,
    'markers': _markers, 'layers': _layers, 'highlight': lambda p: _layers(p, True), 'snap': _snap,
    'layer_base': _layer_base, 'layer_detail': _layer_detail, 'layer_tiles': _layer_tiles,
    'layer_objects': _layer_objects,
    'layer_collision': _layer_collision, 'new': _new, 'open': _open, 'save': _save, 'undo': _undo,
    'redo': lambda p: _undo(p, True), 'zoom_in': _zoom, 'zoom_out': lambda p: _zoom(p, '-'), 'fit': _fit, 'map': _map, 'door': _door,
    'star': _star, 'world': _world, 'link': _link, 'save_all': _save_all, 'neighbours': _neighbours,
}


def pixmap(name: str, size: int = 32) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 32, size / 32)
    _PAINTERS[name](p)
    p.end()
    return pm


@lru_cache(maxsize=None)
def icon(name: str) -> QIcon:
    ic = QIcon()
    for size in (16, 24, 32, 48):
        ic.addPixmap(pixmap(name, size))
    return ic


def names() -> list[str]:
    return sorted(_PAINTERS)


__all__ = ['icon', 'pixmap', 'names', 'emoji_pixmap', 'emoji_family', 'SKULL', 'BUCKET']
