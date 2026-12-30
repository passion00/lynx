"""Cold Signal drawing primitives, local typefaces and cached desktop artwork."""

from __future__ import annotations

from functools import lru_cache
from math import cos, pi, sin
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QImage,
    QImageReader,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)

from lynx_core.appearance import ASSETS, BUNDLED, CUSTOM_WALLPAPER, PRIVATE_WALLPAPER, Appearance
from lynx_core.file_tools import read_regular_file
from lynx_core.profile_storage import DB_ERRORS, ProfileError, active_session
from lynx_core.permission_manager import PermissionKind, get_permission_manager

INK = "#061119"
ICE = "#EAF6FC"
MUTED = "#B5CAD7"
WARNING = "#FF967F"
CLEAR = Qt.PenStyle.NoPen


@lru_cache(maxsize=1)
def font_families() -> tuple[str, ...]:
    """Register the two bundled variable fonts once, after QApplication starts."""
    for name in ("Orbitron", "Oxanium"):
        path = ASSETS / "fonts" / name / f"{name}[wght].ttf"
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))
    return tuple(QFontDatabase.families())


def typeface(look: Appearance, pixels: float, *, display: bool = False) -> QFont:
    available = font_families()
    names = [look.display_font, "Chintzy CPU BRK", "Orbitron"] if display else [look.chat_font]
    names.extend(
        ("Oxanium", QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family())
    )
    families = [name for name in dict.fromkeys(names) if name in available]
    font = QFont()
    if families:
        font.setFamilies(families)
    weight = QFont.Weight.Bold if display else QFont.Weight.Medium
    if font.family() in {"Orbitron", "Oxanium"}:
        # Setting Bold as well as the axis synthesizes a second, heavy outline
        # on Qt's FreeType backend. Use the actual variable font instance.
        font.setVariableAxis(QFont.Tag("wght"), float(weight.value))
    else:
        font.setWeight(weight)
    font.setPixelSize(round(pixels))
    if display:
        font.setStretch(108)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, pixels * 0.033)
    return font


def polygon(*points: tuple[float, float]) -> QPolygonF:
    return QPolygonF([QPointF(*p) for p in points])


def slashes(painter: QPainter, rect: QRectF, color: str) -> None:
    painter.save()
    painter.translate(rect.topLeft())
    painter.scale(rect.width() / 90, rect.height() / 47)
    painter.setPen(CLEAR)
    painter.setBrush(QColor(color))
    for x in (0, 21, 42):
        painter.drawPolygon(polygon((x, 47), (x + 37, 0), (x + 48, 0), (x + 11, 47)))
    painter.restore()


def wordmark(painter: QPainter, rect: QRectF, accent: str) -> None:
    """Angular letter outlines share the same 604 by 86 grid at either size."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(rect.topLeft())
    painter.scale(rect.width() / 604, rect.height() / 86)
    painter.setPen(CLEAR)
    painter.setBrush(QColor(ICE))
    for shape in (
        ((7, 0), (32, 0), (25, 60), (30, 65), (121, 65), (119, 86), (14, 86), (0, 71)),
        (
            (91, 0),
            (124, 0),
            (156, 33),
            (197, 0),
            (230, 0),
            (166, 51),
            (162, 86),
            (137, 86),
            (141, 51),
        ),
        ((234, 15), (256, 32), (250, 86), (226, 86)),
        ((234, 9), (235, 0), (257, 0), (356, 76), (355, 86), (333, 86)),
        ((340, 0), (364, 0), (357, 71), (334, 53)),
        ((378, 0), (414, 0), (440, 25), (421, 39)),
        ((362, 86), (480, 0), (515, 0), (399, 86)),
        ((442, 60), (462, 45), (505, 86), (470, 86)),
    ):
        painter.drawPolygon(polygon(*shape))
    slashes(painter, QRectF(513, 39, 90, 47), accent)
    painter.restore()


def symbol(painter: QPainter, name: str, rect: QRectF, color: str) -> None:
    """Scalable line icons. The nominal view box is 48 square units."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(rect.topLeft())
    painter.scale(rect.width() / 48, rect.height() / 48)
    ink = QColor(color)
    pen = QPen(
        ink, 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin
    )
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    def line(*points: tuple[float, float]) -> None:
        painter.drawPolyline(polygon(*points))

    def solid(*points: tuple[float, float]) -> None:
        painter.setPen(CLEAR)
        painter.setBrush(ink)
        painter.drawPolygon(polygon(*points))

    def bubble(x: int, y: int, w: int, h: int, reverse: bool = False) -> None:
        painter.save()
        if reverse:
            painter.translate(48, 0)
            painter.scale(-1, 1)
        path = QPainterPath(QPointF(x + 5, y))
        path.lineTo(x + w - 5, y)
        path.quadTo(x + w, y, x + w, y + 5)
        path.lineTo(x + w, y + h - 5)
        path.quadTo(x + w, y + h, x + w - 5, y + h)
        path.lineTo(x + 17, y + h)
        path.lineTo(x + 9, y + h + 6)
        path.lineTo(x + 9, y + h)
        path.lineTo(x + 4, y + h)
        path.quadTo(x, y + h, x, y + h - 4)
        path.lineTo(x, y + 5)
        path.quadTo(x, y, x + 5, y)
        painter.drawPath(path)
        painter.restore()

    if name == "continue":
        solid((13, 7), (42, 24), (13, 41))
    elif name == "new":
        bubble(2, 7, 44, 30)
        painter.setBrush(ink)
        for x in (14, 24, 34):
            painter.drawEllipse(QPointF(x, 22.5), 1.4, 1.4)
    elif name == "history":
        bubble(2, 5, 33, 25)
        line((10, 13), (27, 13))
        line((10, 20), (21, 20))
        line(
            (35, 15),
            (43, 15),
            (46, 18),
            (46, 37),
            (44, 39),
            (40, 39),
            (40, 44),
            (32, 39),
            (19, 39),
            (16, 36),
            (16, 31),
        )
    elif name == "memory":
        for y in (3, 13, 23):
            line((24, y), (45, y + 10), (24, y + 21), (3, y + 10), (24, y))
    elif name == "settings":
        teeth = []
        for index in range(8):
            for angle, radius in ((-0.5, 18), (-0.25, 18), (-0.2, 22), (0.2, 22), (0.25, 18)):
                theta = (index + angle) * pi / 4
                teeth.append((24 + radius * cos(theta), 24 + radius * sin(theta)))
        painter.drawPolygon(polygon(*teeth))
        painter.drawEllipse(QPointF(24, 24), 8, 8)
    elif name == "exit":
        painter.drawArc(QRectF(7, 8, 34, 34), 115 * 16, 310 * 16)
        line((24, 4), (24, 23))
    elif name == "menu":
        for y in (11, 24, 37):
            line((6, y), (42, y))
    elif name in {"voice", "mute", "stop_voice"}:
        line((3, 16), (13, 16), (26, 7), (26, 41), (13, 32), (3, 32), (3, 16))
        if name == "voice":
            for radius in (10, 17):
                painter.drawArc(
                    QRectF(27 - radius, 24 - radius, 2 * radius, 2 * radius), -45 * 16, 90 * 16
                )
        elif name == "mute":
            line((33, 18), (44, 30))
            line((33, 30), (44, 18))
        else:
            solid((33, 18), (46, 18), (46, 31), (33, 31))
    elif name == "paperclip":
        path = QPainterPath(QPointF(40, 28))
        path.lineTo(27, 41)
        path.cubicTo(14, 54, -3, 35, 9, 23)
        path.lineTo(27, 5)
        path.cubicTo(36, -4, 50, 9, 40, 19)
        path.lineTo(22, 36)
        path.cubicTo(17, 41, 10, 34, 15, 29)
        path.lineTo(31, 13)
        painter.drawPath(path)
    elif name == "send":
        solid((2, 22), (46, 3), (33, 42), (23, 36), (17, 43), (17, 30), (36, 14), (13, 28))
    elif name == "user":
        pen.setWidthF(1.9)
        painter.setPen(pen)
        painter.drawEllipse(QPointF(24, 24), 22, 22)
        path = QPainterPath(QPointF(14, 43))
        path.cubicTo(4, 32, 11, 17, 23, 14)
        painter.drawPath(path)
        painter.setBrush(QColor(INK))
        painter.drawEllipse(QPointF(41.2, 10.4), 3, 3)
    elif name == "close":
        line((9, 9), (39, 39))
        line((9, 39), (39, 9))
    painter.restore()


def read_wallpaper(path: Path) -> bytes:
    if path in (PRIVATE_WALLPAPER, CUSTOM_WALLPAPER):
        if session := active_session():
            name = "custom" if path == CUSTOM_WALLPAPER else "wallpaper.webp"
            return session.read("appearance", name) or b""
        return b""
    decision = get_permission_manager().check(PermissionKind.READ, path, "wallpaper")
    if not decision.allowed or decision.resolved_target != path:
        return b""
    return read_regular_file(path, 48 * 1024 * 1024)


def load_artwork(path: Path, data: bytes | None = None) -> QImage:
    try:
        if path == BUNDLED:
            reader = QImageReader(str(path))
        else:
            data = read_wallpaper(path) if data is None else data
            if not data or len(data) > 48 * 1024 * 1024:
                return QImage()
            buffer = QBuffer()
            buffer.setData(data)
            buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            reader = QImageReader(buffer)
        if bytes(reader.format()).lower() not in (b"png", b"jpeg", b"webp", b"bmp"):
            return QImage()
        size = reader.size()
        if size.isEmpty() or size.width() * size.height() > 32_000_000:
            return QImage()
        reader.setAutoTransform(True)
        return reader.read()
    except (*DB_ERRORS, ProfileError, OSError, ValueError, RuntimeError):
        return QImage()


def _shade(p: QPainter, area: QRectF, stops: tuple, *, vertical: bool = False) -> None:
    gradient = QLinearGradient(
        area.topLeft(), area.bottomLeft() if vertical else area.topRight()
    )
    for position, alpha in stops:
        gradient.setColorAt(position, QColor(3, 14, 21, alpha))
    p.fillRect(area, gradient)


class Artwork:
    """Keep one decoded image and at most one scaled background per screen."""

    def __init__(self) -> None:
        self.path: Path | None = None
        self.image = QImage()
        self._cache: dict[bool, QPixmap] = {}
        self._key = None

    def select(self, path: Path, decoded: QImage | None = None) -> None:
        """Share a decoded image between the editor and desktop without copying pixels."""
        if self.path != path or (
            decoded is not None and decoded.cacheKey() != self.image.cacheKey()
        ):
            self.path = path
            self.image = decoded if decoded is not None else load_artwork(path)
            self._cache.clear()

    def frame(self, size: QSize, ratio: float, look: Appearance, home: bool) -> QPixmap:
        key = (size, ratio, look.home_opacity, look.chat_opacity, look.accent)
        if key != self._key:
            self._cache.clear()
            self._key = key
        if home not in self._cache:
            frame = QPixmap(size * ratio)
            frame.setDevicePixelRatio(ratio)
            frame.fill(QColor(INK))
            painter = QPainter(frame)
            self._paint(painter, size, look, home)
            painter.end()
            self._cache[home] = frame
        return self._cache[home]

    def _paint(self, p: QPainter, size: QSize, look: Appearance, home: bool) -> None:
        w, h = size.width(), size.height()
        area = QRectF(0, 0, w, h)
        scale = min(w / 1450, h / 941)
        base = QLinearGradient(0, 0, w, h)
        base.setColorAt(0, QColor("#030B10"))
        base.setColorAt(1, QColor("#152D3E" if home else "#0B1E28"))
        p.fillRect(area, base)
        if not self.image.isNull():
            # Anchor the face and retain the full height, including the ear tips.
            bundled = self.path == BUNDLED
            top = (0.067 * h if bundled else 0) if home else 0.066 * h
            height = (h - top) * (1 if bundled else 1.02)
            width = self.image.width() * height / self.image.height()
            target = min(w * (0.79 if home else 0.83), w - width * 0.135)
            left = max(w - width, target - width * (0.72 if bundled else 0.61))
            if home:
                # Let the sky show through beneath the fur, keeping the menu dark.
                light = QRadialGradient(QPointF(target, h * 0.14), h * 0.75)
                light.setColorAt(0, QColor(100, 133, 155, min(185, 3 * look.home_opacity)))
                light.setColorAt(1, QColor(20, 47, 64, 0))
                p.fillRect(area, light)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.setOpacity((look.home_opacity if home else look.chat_opacity) / 100)
            p.drawImage(QRectF(left, top, width, height), self.image)
            p.setOpacity(1)
            if left > 0:
                _shade(p, area, ((0, 255), (left / w, 255), (min(1, left / w + 0.24), 0)))
        _shade(p, area, ((0, 153), (0.25, 105 if home else 170), (0.66, 0)))
        if home:
            extra = max(0, look.home_opacity - 65)
            if extra:
                _shade(p, area, ((0, 3 * extra), (0.45, 3 * extra), (0.64, 0)))
            shade = 255 if self.path == BUNDLED else 95 + 2 * extra
            _shade(
                p,
                area,
                ((0, shade), (0.067, shade), (0.135, 0), (0.68, 0), (0.91, 155), (1, 228)),
                vertical=True,
            )
        else:
            # Preserve legibility over snow or a bright custom image, even at
            # the top of the slider. Only the wallpaper receives this wash.
            opacity = look.chat_opacity
            if opacity > 25:
                p.fillRect(area, QColor(3, 14, 21, round(207 * (opacity - 25) / opacity)))
            _shade(
                p,
                area,
                ((0, 200), (0.066, 255), (0.17, 12), (0.65, 25), (1, 190)),
                vertical=True,
            )
        # Dots are baked into this frame. Idle windows have no paint timer.
        accent = QColor(look.accent)
        step = max(11, round(18 * scale))
        for x in range(0, w, step):
            for y in range(0, h, step):
                edge = min(x, w - x) / w
                fade = max(0, 1 - edge * 13, 1 - x / w * 3 - min(y, h - y) / h * 3)
                if fade:
                    accent.setAlpha(round((120 if home else 160) * fade))
                    dot = max(1, 1.48 * scale)
                    p.fillRect(QRectF(x + step * 0.53, y + step * 0.22, dot, dot), accent)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(look.accent), max(1.3, scale * 2)))
        pad = round(21 * scale)
        arm = round(32 * scale)
        for x, sx in ((pad, 1), (w - pad, -1)):
            for y, sy in ((pad, 1), (h - pad, -1)):
                p.drawPolyline(polygon((x + arm * sx, y), (x, y), (x, y + arm * sy)))
