"""Selectable plain-text conversation with speaker headings and a painted icon gutter."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QPainter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import QTextEdit

from lynx_core.appearance import Appearance
from lynx_core.cold_signal import ICE, MUTED, WARNING, slashes, symbol, typeface

SPEAKER = QTextFormat.Property.UserProperty + 1
SOURCE = QTextFormat.Property.UserProperty + 2


class Transcript(QTextEdit):
    source_clicked = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("transcript")
        self.setAccessibleName("Conversation")
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setUndoRedoEnabled(False)
        self.setTabChangesFocus(True)
        self.viewport().setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.setStyleSheet("QTextEdit { border: 0; background: transparent; }")
        self._scale = 0.0
        self._look = Appearance()
        self._headings: dict[str, QTextCharFormat] = {}
        self._body = QTextCharFormat()
        # Rewrap long documents once, after a resize drag settles. Let the
        # viewport and the composer continue to track each geometry change.
        self._reflow = QTimer(self)
        self._reflow.setSingleShot(True)
        self._reflow.setInterval(100)
        self._reflow.timeout.connect(self._apply_layout)
        self._pending: tuple[Appearance, float] | None = None
        # A QTextDocument can paginate in batches, growing the scroll range
        # after the first paint. Follow those batches only for a reader at the end.
        self._follow = True
        self.verticalScrollBar().valueChanged.connect(self._track_position)
        self.verticalScrollBar().rangeChanged.connect(self._track_range)
        self.setLineWrapMode(QTextEdit.LineWrapMode.FixedPixelWidth)
        self.setLineWrapColumnOrWidth(720)
        self.configure(self._look, 0.65)

    def _track_position(self, value: int) -> None:
        self._follow = self.verticalScrollBar().maximum() - value < 8

    def _track_range(self, minimum: int, maximum: int) -> None:
        if self._follow:
            self.verticalScrollBar().setValue(maximum)

    def configure(self, look: Appearance, scale: float) -> None:
        self._pending = (look, scale)
        self._queue_layout()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.viewport().width() != self.lineWrapColumnOrWidth():
            self._queue_layout()

    def _queue_layout(self) -> None:
        if self.document().blockCount() > 350:
            self._reflow.start()
        else:
            self._apply_layout()

    def _apply_layout(self) -> None:
        self._reflow.stop()
        width = self.viewport().width()
        style = self._pending
        self._pending = None
        restyle = style and self._update_formats(*style)
        if not restyle and width == self.lineWrapColumnOrWidth():
            return
        document = self.document()
        bar = self.verticalScrollBar()
        follow = bar.maximum() - bar.value() < 8
        anchor = self.cursorForPosition(QPoint(self._gutter, 0))
        offset = self.cursorRect(anchor).top()
        document.setLayoutEnabled(False)
        try:
            if width > 0 and width != self.lineWrapColumnOrWidth():
                self.setLineWrapColumnOrWidth(width)
            if restyle and not document.isEmpty():
                self._restyle()
        finally:
            document.setLayoutEnabled(True)
        self._follow = follow
        if follow:
            bar.setValue(bar.maximum())
        else:
            # Ask Qt for the final range before returning to the reader's anchor.
            # Otherwise the first, partial page can clamp it near the beginning.
            height = document.documentLayout().documentSize().height()
            bar.setMaximum(max(0, round(height) - self.viewport().height()))
            top = self.cursorRect(anchor).top()
            bar.setValue(bar.value() + top - offset)

    def _update_formats(self, look: Appearance, scale: float) -> bool:
        old = self._look
        if self._scale == scale and (
            old.accent,
            old.font_scale,
            old.display_font,
            old.chat_font,
        ) == (look.accent, look.font_scale, look.display_font, look.chat_font):
            return False
        self._scale = scale
        self._look = look
        self._gutter = round(94 * scale)
        factor = look.font_scale / 100
        heading = typeface(look, max(12, 26 * scale * factor), display=True)
        body = typeface(look, max(14, 35 * scale * factor))
        self._body.setFont(body)
        self._body.setForeground(QColor(ICE))
        self._citation = QTextCharFormat()
        self._citation.setFont(typeface(look, max(13, 20 * scale * factor)))
        self._citation.setFontUnderline(True)
        self._citation.setForeground(QColor(look.accent))
        for role, color in (
            ("user", MUTED),
            ("assistant", look.accent),
            ("system", MUTED),
            ("error", WARNING),
        ):
            fmt = QTextCharFormat()
            fmt.setFont(heading)
            fmt.setForeground(QColor(color))
            self._headings[role] = fmt
        return True

    def _block_format(self, role: str, first: bool = False, handle: str = "") -> QTextBlockFormat:
        block = QTextBlockFormat()
        block.setLeftMargin(self._gutter)
        block.setRightMargin(3)
        if handle:
            block.setProperty(SOURCE, handle)
            block.setTopMargin(round(8 * self._scale))
        if role:
            block.setProperty(SPEAKER, role)
            if not first:
                block.setTopMargin(round(43 * self._scale))
            block.setBottomMargin(round(10 * self._scale))
        return block

    def _restyle(self) -> None:
        """Keep cursor positions, selection and transient text intact on a font change."""
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        while True:
            role = cursor.blockFormat().property(SPEAKER) or ""
            handle = cursor.blockFormat().property(SOURCE) or ""
            cursor.setBlockFormat(self._block_format(role, cursor.position() == 0, handle))
            cursor.movePosition(
                QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
            )
            cursor.setCharFormat(self._citation if handle else self._headings.get(role, self._body))
            if not cursor.movePosition(QTextCursor.MoveOperation.NextBlock):
                break
        cursor.endEditBlock()

    def append_message(self, role: str, name: str, text: str) -> tuple[int, int]:
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.beginEditBlock()
        if cursor.position():
            cursor.insertBlock(self._block_format(role), self._headings[role])
        else:
            cursor.setBlockFormat(self._block_format(role, True))
        cursor.insertText(name.upper(), self._headings[role])
        cursor.insertBlock(self._block_format(""), self._body)
        start = cursor.position()
        cursor.insertText(text, self._body)
        cursor.endEditBlock()
        return start, cursor.position()

    def insert_reply(self, start: int, end: int, text: str) -> int:
        """Qt counts UTF-16 units. Use the document's offsets even for replaced text."""
        cursor = QTextCursor(self.document())
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(text, self._body)
        return cursor.position()

    def append_source(self, handle: str, label: str) -> None:
        """Only application-created blocks can be activated. Never parse text as a link."""
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertBlock(self._block_format("", handle=handle), self._citation)
        cursor.insertText(label, self._citation)

    def _source_at(self, point: QPoint) -> str:
        return self.cursorForPosition(point).blockFormat().property(SOURCE) or ""

    def mouseMoveEvent(self, event) -> None:
        super().mouseMoveEvent(event)
        cursor = (Qt.CursorShape.PointingHandCursor if self._source_at(event.position().toPoint())
                  else Qt.CursorShape.IBeamCursor)
        self.viewport().setCursor(cursor)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and not self.textCursor().hasSelection():
            handle = self._source_at(event.position().toPoint())
            if handle:
                self.source_clicked.emit(handle)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        layout = self.document().documentLayout()
        scroll = self.verticalScrollBar().value()
        block = self.cursorForPosition(QPoint(self._gutter, 0)).block()
        if block.previous().isValid():
            block = block.previous()
        while block.isValid():
            y = layout.blockBoundingRect(block).top() - scroll
            if y > self.viewport().height():
                break
            role = block.blockFormat().property(SPEAKER)
            s = self._scale
            if role == "user":
                symbol(painter, "user", QRectF(0, y + 3 * s, 62 * s, 62 * s), MUTED)
            elif role == "assistant":
                slashes(painter, QRectF(1, y + 10 * s, 58 * s, 34 * s), self._look.accent)
            block = block.next()
        painter.end()
