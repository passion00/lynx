"""Persistent Home and Chat pages. Buttons are native focusable Qt controls."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import QDir, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from lynx_core.appearance import ASSETS, Appearance
from lynx_core.cold_signal import (
    CLEAR,
    ICE,
    INK,
    WARNING,
    Artwork,
    polygon,
    slashes,
    symbol,
    typeface,
    wordmark,
)
from lynx_core.transcript import Transcript
from lynx_core.turn_types import Mode

CENTER = Qt.AlignmentFlag.AlignCenter
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
STRONG = Qt.FocusPolicy.StrongFocus


class ModeSelector(QComboBox):
    """Keep the stored mode independent of the translated display labels."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        for mode in Mode:
            self.addItem(mode.value.title(), mode.value)
        self.select_mode(Mode.AUTO)

    def select_mode(self, mode: str) -> None:
        self.setCurrentIndex(self.findData(str(mode)))


def _focus(p: QPainter, widget: QWidget, accent: str) -> None:
    if widget.hasFocus():
        p.setPen(QPen(QColor(accent), 1.3, Qt.PenStyle.DashLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(widget.rect()).adjusted(1, 1, -1, -1), 4, 4)


class IconButton(QAbstractButton):
    def __init__(self, icon: str, title: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.icon_name = icon
        self.setText(title)
        self.setToolTip(title)
        self.setAccessibleName(title)
        self.setFocusPolicy(STRONG)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.look = Appearance()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
            self.click()
            return
        super().keyPressEvent(event)

    def enterEvent(self, event) -> None:
        self.update()

    def leaveEvent(self, event) -> None:
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        accent = self.look.accent
        color = accent if self.underMouse() or self.isDown() else ICE
        if not self.isEnabled():
            color = "#69818F"
        if self.icon_name == "logo":
            wordmark(p, QRectF(self.rect()).adjusted(5, 6, -5, -6), accent)
        else:
            icon = self.icon_name
            if icon == "voice" and not self.isChecked():
                icon = "mute"
            edge = 0.72 * min(self.width(), self.height())
            area = QRectF((self.width() - edge) / 2, (self.height() - edge) / 2, edge, edge)
            symbol(p, icon, area, color)
        _focus(p, self, accent)


class MenuButton(IconButton):
    selected = Signal()
    step = Signal(int)

    def __init__(self, icon: str, title: str, parent: QWidget):
        super().__init__(icon, title, parent)
        self.highlight = False
        self.setMouseTracking(True)
        self.setToolTip("")

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.selected.emit()

    def mouseMoveEvent(self, event) -> None:
        if self.isEnabled() and not self.hasFocus():
            self.setFocus(Qt.FocusReason.MouseFocusReason)
        super().mouseMoveEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.step.emit(1 if event.key() == Qt.Key.Key_Down else -1)
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        color = ICE if self.isEnabled() else "#7D939F"
        if self.highlight and self.isEnabled():
            color = INK
            p.setPen(CLEAR)
            accent = QColor(self.look.accent)
            p.setBrush(accent.darker(115) if self.isDown() else accent)
            for edge, width in ((0.68, 0.17), (0.34, 0.17)):
                right = w - h * edge
                p.drawPolygon(
                    polygon(
                        (right, 0),
                        (right + width * h, 0),
                        (right + (width - 0.73) * h, h),
                        (right - 0.73 * h, h),
                    )
                )
            p.drawPolygon(polygon((0.14 * h, 0), (w - 0.85 * h, 0), (w - 1.58 * h, h), (0, h)))
        symbol(p, self.icon_name, QRectF(0.44 * h, 0.09 * h, 0.82 * h, 0.82 * h), color)
        p.setPen(QColor(color))
        p.drawText(QRectF(1.87 * h, 0, w - 3.4 * h, h), LEFT, self.text().upper())


class LocalMode(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAccessibleName("Local mode")
        self.look = Appearance()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor(ICE))
        p.drawText(
            self.rect(),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            "LOCAL MODE",
        )
        radius = self.height() * 0.136
        x = self.width() - self.fontMetrics().horizontalAdvance("LOCAL MODE") - 3.3 * radius
        p.setPen(CLEAR)
        accent = QColor(self.look.accent)
        for factor, alpha in ((2.4, 18), (1.6, 33), (1.0, 255)):
            accent.setAlpha(alpha)
            p.setBrush(accent)
            p.drawEllipse(QPointF(x, self.height() / 2), radius * factor, radius * factor)


class HomePage(QWidget):
    def __init__(self):
        super().__init__()
        self.local = LocalMode(self)
        self.buttons = [
            MenuButton(icon, title, self)
            for icon, title in (
                ("continue", "Continue"),
                ("new", "New Chat"),
                ("history", "Conversations"),
                ("memory", "Memory"),
                ("settings", "Settings"),
                ("exit", "Exit"),
            )
        ]
        (self.resume, self.new, self.history, self.memory, self.settings, self.exit) = (
            self.buttons
        )
        self.current = self.new
        self.logo_rect = QRectF()
        self.look = Appearance()
        for button in self.buttons:
            button.selected.connect(self._select)
            button.step.connect(self._step)

    def select(self, button: MenuButton) -> None:
        self.current.highlight = False
        self.current.update()
        self.current = button
        button.highlight = True
        button.update()
        if not button.hasFocus():
            button.setFocus()

    def _select(self) -> None:
        self.select(self.sender())

    def _step(self, step: int) -> None:
        index = self.buttons.index(self.current)
        for offset in range(1, len(self.buttons) + 1):
            button = self.buttons[(index + step * offset) % len(self.buttons)]
            if button.isEnabled():
                self.select(button)
                return

    def arrange(self, look: Appearance, width: int, height: int, scale: float) -> None:
        self.look = self.local.look = look
        self.local.setFont(typeface(look, max(11, 18 * scale), display=True))
        self.local.setGeometry(
            round(width * 0.62),
            round(height * 0.031),
            round(width * 0.344),
            round(height * 0.043),
        )
        self.logo_rect = QRectF(width * 0.065, height * 0.143, 604 * scale, 86 * scale)
        row = round(58 * scale)
        font = typeface(look, max(15, 32 * scale * look.font_scale / 100), display=True)
        required = max(
            QFontMetrics(font).horizontalAdvance(b.text().upper()) for b in self.buttons
        )
        band = min(width * 0.54, max(559 * scale, required + row * 3.5))
        if required > band - row * 3.45:
            font.setPixelSize(int(font.pixelSize() * (band - row * 3.45) / required))
        for i, button in enumerate(self.buttons):
            button.look = look
            button.setFont(font)
            y = height * (0.309 + 0.0775 * i + (0.018 if i == 5 else 0))
            button.setGeometry(round(width * 0.057), round(y), round(band), row)
            button.update()
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        wordmark(p, self.logo_rect, self.look.accent)
        color = QColor(self.look.accent)
        color.setAlpha(140)
        p.setPen(color)
        y = (self.settings.geometry().bottom() + self.exit.y()) / 2
        p.drawLine(
            QPointF(self.exit.x() + self.exit.height() * 0.45, y),
            QPointF(self.exit.x() + self.exit.width() * 0.77, y),
        )


class SendButton(IconButton):
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        stop = self.icon_name == "stop"
        color = QColor(WARNING if stop else self.look.accent)
        if not self.isEnabled():
            color = QColor("#6B93A2")
        elif self.isDown():
            color = color.darker(115)
        elif self.underMouse():
            color = color.lighter(120)
        p.setPen(CLEAR)
        p.setBrush(color)
        p.drawPolygon(
            polygon(
                (w * 0.15, h * 0.1),
                (w * 0.75, h * 0.1),
                (w * 0.57, h * 0.9),
                (w * 0.03, h * 0.9),
            )
        )
        slashes(p, QRectF(w * 0.66, h * 0.23, w * 0.3, h * 0.54), color.name())
        if stop:
            p.setPen(QColor(INK))
            p.drawText(QRectF(w * 0.1, 0, w * 0.56, h), CENTER, "STOP")
        else:
            symbol(p, "send", QRectF(w * 0.235, h * 0.24, w * 0.24, h * 0.52), INK)
        _focus(p, self, self.look.accent)


class Composer(QWidget):
    def __init__(self):
        super().__init__()
        self.look = Appearance()
        self.attach = IconButton("paperclip", "Attach files")
        self.input = QLineEdit()
        self.input.setObjectName("draft")
        self.input.setPlaceholderText("Message Lynx…")
        self.input.setAccessibleName("Message Lynx")
        self.input.setMaxLength(2_147_483_647)
        self.input.setFrame(False)
        self.stop_voice = IconButton("stop_voice", "Stop Voice")
        self.send = SendButton("send", "Send")
        self.stop = SendButton("stop", "Stop Generation")
        self.stop.hide()
        self.stop.setEnabled(False)
        row = QHBoxLayout(self)
        row.addWidget(self.attach)
        row.addWidget(self.input, 1)
        row.addWidget(self.stop_voice)
        row.addWidget(self.send)
        row.addWidget(self.stop)

    def arrange(self, look: Appearance, scale: float) -> None:
        self.look = look
        height = max(50, round(85 * scale))
        self.setFixedHeight(height)
        pad = round(height * 0.08)
        self.layout().setContentsMargins(2 * pad, pad, pad, pad)
        self.input.setTextMargins(round(0.18 * height), 0, 0, 0)
        self.layout().setSpacing(round(height * 0.2))
        for button in (self.attach, self.stop_voice, self.send, self.stop):
            button.look = look
            wide = button in (self.send, self.stop)
            button.setFixedSize(round(height * (1.87 if wide else 0.7)), round(height * 0.79))
            button.update()
        self.stop.setFont(typeface(look, max(11, 18 * scale), display=True))
        self.input.setFont(typeface(look, max(15, 29 * scale * look.font_scale / 100)))
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width() - 1, self.height() - 1
        cut = h * 0.13
        p.setPen(QPen(QColor(self.look.accent), 1.5 if self.input.hasFocus() else 1))
        p.setBrush(QColor(9, 26, 36, 203))
        p.drawPolygon(
            polygon(
                (1, cut),
                (cut, 1),
                (w - cut, 1),
                (w, cut),
                (w, h - cut),
                (w - cut, h),
                (cut, h),
                (1, h - cut),
            )
        )
        button = self.stop if not self.stop.isHidden() else self.send
        for x in (self.input.x() - h * 0.1, button.x() - h * 0.1):
            p.drawLine(QPointF(x, h * 0.26), QPointF(x, h * 0.74))


class HistoryPanel(QFrame):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("history")
        self.new_chat = QPushButton("New Chat")
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search titles and messages")
        self.search.setAccessibleName("Search titles and messages")
        self.search.setClearButtonEnabled(True)
        self.conversations = QListWidget()
        self.conversations.setAccessibleName("Conversations")
        self.conversations.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.conversations.setSpacing(2)
        self.rename = QPushButton("Rename…")
        self.delete = QPushButton("Delete…")
        self.memory = QPushButton("Memory Manager")
        self.exit = QPushButton("Exit")
        layout = QVBoxLayout(self)
        layout.addWidget(self.new_chat)
        layout.addWidget(self.search)
        layout.addWidget(self.conversations, 1)
        actions = QHBoxLayout()
        actions.addWidget(self.rename)
        actions.addWidget(self.delete)
        layout.addLayout(actions)
        layout.addWidget(self.memory)
        layout.addWidget(self.exit)
        self.hide()


class ChatPage(QWidget):
    def __init__(self):
        super().__init__()
        self.look = Appearance()
        self.history = HistoryPanel(self)
        self.menu = IconButton("menu", "Conversations", self)
        self.menu.setCheckable(True)
        self.home = IconButton("logo", "Home", self)
        self.mode = ModeSelector(self)
        self.mode.setAccessibleName("Reasoning mode for this session")
        self.mode.setToolTip("Session override. Set the default in Model settings.")
        self.sources = QPushButton("Sources", self)
        self.sources.setAccessibleName("Select and manage local sources")
        self.source_name = ""
        self.actions = QPushButton("Actions", self)
        self.actions.setAccessibleName("Last answer, operations and sources")
        self.actions.setEnabled(False)
        for control in (self.mode, self.sources, self.actions):
            control.setFocusPolicy(STRONG)
            control.setObjectName("turnControl")
        self.local = LocalMode(self)
        self.voice = IconButton("voice", "Voice", self)
        self.voice.setCheckable(True)
        self.settings = IconButton("settings", "Settings", self)
        self.content = QWidget(self)
        self.transcript = Transcript()
        self.thinking_label = QLabel("Thinking")
        self.thinking = QTextEdit()
        self.thinking.setObjectName("thinking")
        self.thinking.setReadOnly(True)
        self.thinking.setAccessibleName("Temporary model reasoning")
        self.thinking.setTabChangesFocus(True)
        self.thinking_label.hide()
        self.thinking.hide()
        self.attachments = QListWidget()
        self.attachments.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.attachments.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.attachments.setAccessibleName("Selected attachments")
        self.attachments.hide()
        self.remove = QPushButton("Remove selected")
        self.remove.hide()
        self.search_attachments = QCheckBox("Search passages")
        self.search_attachments.setAccessibleName("Search passages in attachments for one turn")
        self.search_attachments.setToolTip(
            "Use temporary passage search for TXT, Markdown, PDF or DOCX instead of full text."
        )
        self.search_attachments.hide()
        self.composer = Composer()
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.thinking_label)
        layout.addWidget(self.thinking)
        layout.addWidget(self.transcript, 1)
        files = QHBoxLayout()
        files.addWidget(self.attachments)
        file_actions = QVBoxLayout()
        file_actions.setSpacing(2)
        file_actions.addWidget(self.search_attachments)
        file_actions.addWidget(self.remove)
        files.addLayout(file_actions)
        layout.addLayout(files)
        layout.addWidget(self.composer)
        self.menu.toggled.connect(self.toggle_history)

    def toggle_history(self, show: bool) -> None:
        self.history.setVisible(show)
        self._arrange_content()
        if show:
            self.history.search.setFocus()
        elif self.composer.input.isEnabled():
            self.composer.input.setFocus()

    def _arrange_content(self) -> None:
        w, h = self.width(), self.height()
        top = round(0.165 * h)
        bottom = round(0.873 * h)
        side = round(w * 0.083)
        left = side
        if not self.history.isHidden():
            panel = max(235, min(round(0.26 * w), 370))
            x = round(0.037 * w)
            self.history.setGeometry(x, round(0.121 * h), panel, bottom - round(0.121 * h))
            left = x + panel + 16
            side = x
            top = round(0.121 * h)
        self.content.setGeometry(left, top, w - left - side, bottom - top)

    def resizeEvent(self, event) -> None:
        self._arrange_content()

    def set_source(self, name: str, status: str) -> None:
        self.source_name = name
        self.sources.setToolTip(f"<qt>{escape(status)}</qt>" if "<" in status else status)
        self.sources.setAccessibleDescription(status)
        self._source_label()

    def _source_label(self) -> None:
        label = "Sources" if not self.source_name else "● " + self.source_name
        self.sources.setText(self.sources.fontMetrics().elidedText(
            label, Qt.TextElideMode.ElideMiddle, self.sources.width() - 14
        ).replace("&", "&&"))

    def arrange(self, look: Appearance, w: int, h: int, scale: float) -> None:
        self.look = self.local.look = look
        for button in (self.menu, self.home, self.voice, self.settings):
            button.look = look
            button.update()
        y = round(0.052 * h)
        edge = max(32, round(53 * scale))
        right = w - round(0.032 * w)
        self.menu.setGeometry(round(0.033 * w), y - edge // 2, edge, edge)
        self.home.setGeometry(
            round(0.08 * w) - 5,
            y - round(12.5 * scale) - 6,
            round(174 * scale) + 10,
            round(25 * scale) + 12,
        )
        self.settings.setGeometry(right - edge, y - edge // 2, edge, edge)
        self.voice.setGeometry(right - round(1.37 * edge) - edge, y - edge // 2, edge, edge)
        self.local.setFont(typeface(look, max(11, 18 * scale), display=True))
        local_width = self.local.fontMetrics().horizontalAdvance("LOCAL MODE") + round(38 * scale)
        self.local.setGeometry(right - round(3.4 * edge) - local_width, y - round(20 * scale),
                               local_width, round(40 * scale))
        left = self.home.geometry().right() + round(35 * scale)
        gap = max(6, round(14 * scale))
        room = self.local.x() - left - 4 * gap
        font = typeface(look, min(19, max(12, 20 * scale * look.font_scale / 100)))
        metrics = QFontMetrics(font)
        height = max(28, round(46 * scale))
        mode_width = metrics.horizontalAdvance("Instant") + 36
        action_width = metrics.horizontalAdvance("Actions · 4") + 16
        source_width = min(round(265 * scale), room - mode_width - action_width)
        for control, width in ((self.mode, mode_width), (self.sources, source_width),
                               (self.actions, action_width)):
            control.setFont(font)
            control.setGeometry(left, y - height // 2, width, height)
            left += width + gap
        self._source_label()
        self._arrange_content()
        self.content.layout().setSpacing(max(6, round(11 * scale)))
        self.transcript.setViewportMargins(round(11 * scale), 0, round(6 * scale), 0)
        self.transcript.configure(look, scale)
        self.thinking.setFixedHeight(round(0.119 * h))
        self.thinking.setFont(typeface(look, max(14, 18 * scale)))
        self.attachments.setFixedHeight(round(0.094 * h))
        self.composer.arrange(look, scale)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setPen(QColor(self.look.accent))
        w, h = self.width(), self.height()
        p.drawLine(QPointF(w * 0.037, h * 0.091), QPointF(w * 0.963, h * 0.091))
        x = self.voice.x() - self.voice.width() * 0.5
        p.drawLine(QPointF(x, h * 0.037), QPointF(x, h * 0.067))


class SignalBars(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.look = Appearance()
        self.busy = False
        self.phase = 0
        self.timer = QTimer(self)
        self.timer.setInterval(170)
        self.timer.timeout.connect(self._tick)

    def refresh(self) -> None:
        # A minimized window can still report its children as visible when
        # a later worker status arrives.
        if (
            self.busy
            and self.isVisible()
            and not self.window().isMinimized()
            and not self.look.reduced_motion
        ):
            self.timer.start()
        else:
            self.timer.stop()
            self.phase = 0
        self.update()

    def _tick(self) -> None:
        self.phase = (self.phase + 1) % 5
        self.update()

    def showEvent(self, event) -> None:
        self.refresh()

    def hideEvent(self, event) -> None:
        self.timer.stop()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        step = self.width() / 5
        for index in range(5):
            bar = (0.31, 0.56, 1, 0.65, 0.36)[(index + self.phase) % 5]
            p.fillRect(
                QRectF(
                    index * step, self.height() * (1 - bar), step * 0.55, self.height() * bar
                ),
                QColor(self.look.accent),
            )


class ContextMeter(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.look = Appearance()
        self.fraction = 0.0

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(CLEAR)
        h = self.height()
        step = (self.width() - h * 0.32) / 8
        for i in range(8):
            x = i * step
            shape = polygon(
                (x, h), (x + h * 0.45, 0), (x + h * 0.45 + step * 0.77, 0), (x + step * 0.77, h)
            )
            p.setBrush(QColor("#344954"))
            p.drawPolygon(shape)
            fill = min(1, max(0, self.fraction * 8 - i))
            if fill:
                p.save()
                p.setClipRect(QRectF(x, 0, (step * 0.77 + h * 0.45) * fill, h))
                p.setBrush(QColor(self.look.accent if self.fraction < 1 else WARNING))
                p.drawPolygon(shape)
                p.restore()


class KeyHints(QWidget):
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.height() / 34
        p.setPen(QPen(QColor(ICE), max(1.2, 1.6 * s)))
        x = 2 * s
        for key in ("up", "down", "enter"):
            w = 47 if key == "enter" else 31
            p.drawRoundedRect(QRectF(x, 2 * s, w * s, 29 * s), 4 * s, 4 * s)
            p.save()
            p.translate(x, 0)
            p.scale(s, s)
            if key == "enter":
                p.drawPolyline(polygon((31, 10), (31, 19), (14, 19)))
                p.drawPolyline(polygon((19, 15), (14, 19), (19, 23)))
            else:
                if key == "down":
                    p.translate(0, 34)
                    p.scale(1, -1)
                p.drawPolyline(polygon((11, 15), (15, 11), (19, 15)))
                p.drawLine(15, 11, 15, 24)
            p.restore()
            x += (w + 12) * s
            if key != "up":
                hint = "NAVIGATE" if key == "down" else "SELECT"
                x += 8 * s
                p.drawText(QRectF(x, 0, self.width() - x, self.height()), LEFT, hint)
                x += self.fontMetrics().horizontalAdvance(hint) + 48 * s


class StatusStrip(QWidget):
    """Model, lifecycle actions and keyboard or context feedback shared by both pages."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.look = Appearance()
        self.home = True
        self.scale = 1.0
        self.bars = SignalBars(self)
        self.model = QLabel(self)
        self.status = QLabel(self)
        self.context = QLabel(self)
        for label in (self.model, self.status, self.context):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setAlignment(LEFT)
        self.hints = KeyHints(self)
        self.meter = ContextMeter(self)
        self.retry = QPushButton("Retry server", self)
        self.retry.hide()
        self.skip = QPushButton("Skip summary", self)
        self.skip.hide()
        self.model_name = ""
        self.status_text = ""
        self.line = (0, 0)

    def set_model(self, model: str) -> None:
        # Show a readable identifier in the strip, keeping the exact selection on hover.
        short = model.split("/")[-1].split(":")[0].removesuffix(".gguf")
        for suffix in ("-gguf", "-instruct", "-Q4_K_M"):
            short = short.removesuffix(suffix)
        self.model_name = short.replace("-", " ").upper()
        self.model.setToolTip("Configured model\n" + model)
        self.arrange()

    def set_status(self, text: str, *, busy: bool = False) -> None:
        self.status_text = text.upper()
        self.status.setToolTip(text)
        self.bars.busy = busy
        self.bars.refresh()
        self.arrange()

    def set_context(self, label: str, note: str, fraction: float) -> None:
        self.context.setText(label)
        self.context.setToolTip(note)
        self.context.setAccessibleDescription(note)
        self.meter.setToolTip(note)
        self.meter.setAccessibleName(label)
        self.meter.fraction = fraction
        self.meter.update()
        self.arrange()

    def arrange(self) -> None:
        w, h = self.width(), self.height()
        s = self.scale
        font = typeface(self.look, max(10, 17.5 * s), display=True)
        for label in (self.status, self.model, self.hints, self.context):
            label.setFont(font)
        metrics = QFontMetrics(font)
        self.bars.look = self.meter.look = self.look
        self.bars.setGeometry(
            round(w * 0.038), round(h / 2 - 15 * s), round(44 * s), round(28 * s)
        )
        left = round(w * 0.079)
        right = round(w * 0.963)
        action = self.skip if not self.skip.isHidden() else self.retry
        active = not action.isHidden()
        self.hints.setVisible(self.home and not active)
        self.context.setVisible(not self.home and not active)
        self.meter.setVisible(not self.home and not active)
        if active:
            button = action.sizeHint()
            right -= button.width()
            action.setGeometry(
                right, (h - button.height()) // 2, button.width(), button.height()
            )
        elif self.home:
            width = (
                metrics.horizontalAdvance("NAVIGATE")
                + metrics.horizontalAdvance("SELECT")
                + round(211 * round(34 * s) / 34)
                + 4
            )
            right -= width
            self.hints.setGeometry(right, round(h / 2 - 17 * s), width, round(34 * s))
        else:
            right -= round(140 * s)
            self.meter.setGeometry(right, round(h / 2 - 8 * s), round(140 * s), round(16 * s))
            width = metrics.horizontalAdvance(self.context.text()) + 4
            right -= width + round(26 * s)
            self.context.setGeometry(right, 0, width, h)
        room = right - left
        text = "  /    " + self.status_text
        status_width = min(metrics.horizontalAdvance(text) + 4, int(room * 0.69))
        model_width = min(
            metrics.horizontalAdvance(self.model_name) + 4, room - status_width - round(40 * s)
        )
        self.model.setText(
            metrics.elidedText(self.model_name, Qt.TextElideMode.ElideRight, model_width)
        )
        self.model.setGeometry(left, 0, model_width, h)
        left += model_width + round(12 * s)
        self.status.setText(metrics.elidedText(text, Qt.TextElideMode.ElideRight, status_width))
        self.status.setGeometry(left, 0, status_width, h)
        self.line = (left + status_width + round(30 * s), right - round(36 * s))
        self.update()

    def paintEvent(self, event) -> None:
        start, end = self.line
        if end > start:
            p = QPainter(self)
            p.setPen(QColor(self.look.accent))
            p.drawLine(start, self.height() // 2, end, self.height() // 2)


class Desktop(QWidget):
    def __init__(self, look: Appearance):
        super().__init__()
        self.look = look
        self.art = Artwork()
        self.stack = QStackedWidget(self)
        self.home = HomePage()
        self.chat = ChatPage()
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.chat)
        self.footer = StatusStrip(self)
        self.stack.currentChanged.connect(self._page_changed)
        self.configure(look)

    @property
    def at_home(self) -> bool:
        return self.stack.currentWidget() is self.home

    def _page_changed(self) -> None:
        self.footer.home = self.at_home
        self.footer.arrange()
        self.update()

    def configure(self, look: Appearance, decoded: QImage | None = None) -> None:
        self.look = self.footer.look = look
        self.art.select(look.wallpaper_path(), decoded)
        self._arrange()
        self.footer.bars.refresh()
        self.update()

    def _arrange(self) -> None:
        w, h = self.width(), self.height()
        scale = max(0.49, min(w / 1450, h / 941))
        self.stack.setGeometry(0, 0, w, h)
        self.footer.setGeometry(0, round(h * 0.887), w, round(h * 0.097))
        self.footer.scale = scale
        self.home.arrange(self.look, w, h, scale)
        self.chat.arrange(self.look, w, h, scale)
        self.footer.arrange()

    def resizeEvent(self, event) -> None:
        self._arrange()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.drawPixmap(
            0, 0, self.art.frame(self.size(), self.devicePixelRatioF(), self.look, self.at_home)
        )


def style_sheet(look: Appearance) -> str:
    QDir.setSearchPaths("lynxicons", [str(ASSETS)])
    return """
        QMainWindow, QDialog, QMessageBox, QWidget#history, QMenu {
            background: #071822; color: #EAF6FC;
        }
        QLabel, QCheckBox { color: #EAF6FC; }
        QLineEdit, QListWidget, QTableWidget, QPlainTextEdit, QTextEdit#thinking,
        QSpinBox, QDoubleSpinBox, QComboBox, QComboBox QAbstractItemView {
            background: #0C2330; color: #EAF6FC; padding: 5px;
            border: 1px solid #30505F; border-radius: 4px;
            alternate-background-color: #102B38;
            selection-background-color: #236176; selection-color: white;
        }
        QLineEdit#draft { background: transparent; border: none; padding: 0; }
        QPushButton#turnControl, QComboBox#turnControl {
            padding: 2px 5px; background: #0C2330;
        }
        QPushButton#turnControl:hover, QComboBox#turnControl:hover {
            background-color: #174359; border-color: ACCENT;
        }
        QLineEdit, QPlainTextEdit { placeholder-text-color: #B5CAD7; }
        QWidget#history { border: 1px solid #30505F; border-radius: 6px; }
        QListWidget::item { padding: 5px; }
        QListWidget::item:selected { background-color: #185369; color: white; }
        QMenu { border: 1px solid #315465; padding: 5px; }
        QMenu::item { padding: 8px 24px 8px 16px; }
        QMenu::separator { height: 1px; background: #30505F; margin: 5px; }
        QTabWidget::pane { border: 1px solid #325467; background-color: #0A1D28; }
        QTabBar::tab, QHeaderView::section, QPushButton {
            background: #103041; border: 1px solid #345467; padding: 6px 10px;
            color: #EAF6FC; border-radius: 4px;
        }
        QHeaderView::section { border-radius: 0; }
        QFrame#accentLine { background-color: ACCENT; }
        QSlider:horizontal { min-height: 22px; }
        QSlider::groove:horizontal { height: 4px; background-color: #284957; }
        QSlider::sub-page:horizontal { background-color: ACCENT; }
        QSlider::handle:horizontal {
            width: 12px; margin: -5px 0; background: #EAF6FC;
            border: 1px solid ACCENT; border-radius: 6px;
        }
        QSlider::handle:horizontal:focus { background: ACCENT; border: 2px solid white; }
        QComboBox::drop-down { border: none; width: 22px; }
        QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button,
        QDoubleSpinBox::down-button { border: none; width: 22px; }
        QComboBox::down-arrow, QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
            image: url(lynxicons:chevron-down.svg); width: 11px; height: 7px;
        }
        QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
            image: url(lynxicons:chevron-up.svg); width: 11px; height: 7px;
        }
        QPushButton:hover, QTabBar::tab:hover { background: #174359; }
        QPushButton:disabled, QMenu::item:disabled, QLineEdit:disabled { color: #7B929F; }
        QTabBar::tab:selected, QPushButton:pressed, QPushButton:default, QMenu::item:selected {
            background-color: ACCENT; color: #061119; border-color: ACCENT;
        }
        QPushButton:focus, QLineEdit:focus, QListWidget:focus, QComboBox:focus,
        QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTableWidget:focus {
            border-color: ACCENT;
        }
        QScrollBar:vertical { background: transparent; width: 7px; }
        QScrollBar::handle:vertical { background: #486573; min-height: 20px; border-radius: 3px; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
        QToolTip { background-color: #0F2937; color: #EAF6FC; border: 1px solid #446373; }
    """.replace("ACCENT", look.accent)
