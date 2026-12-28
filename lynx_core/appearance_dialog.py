"""Local appearance preferences with live Home and Chat previews."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from lynx_core.appearance import BUNDLED, Appearance, readable_accent
from lynx_core.cold_signal import (
    CLEAR,
    ICE,
    INK,
    MUTED,
    Artwork,
    font_families,
    load_artwork,
    polygon,
    slashes,
    symbol,
    typeface,
    wordmark,
)
from lynx_core.settings import save_appearance


class Preview(QWidget):
    """Synthetic samples use the same fonts, image fit and gradients as the window."""

    def __init__(self, look: Appearance, image: QImage):
        super().__init__()
        self.setAccessibleName("Live Home and Chat previews")
        self.look = look
        self.art = Artwork()
        self.art.select(look.wallpaper_path(), image)
        self.setMinimumSize(292, 322)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        size = QSize(self.width(), self.height() // 2 - 32)
        w, h = size.width(), size.height()
        look = self.look
        for home in (True, False):
            p.save()
            if not home:
                p.translate(0, self.height() // 2 + 6)
            p.setFont(typeface(Appearance(), 12, display=True))
            p.setPen(QColor(MUTED))
            p.drawText(0, 15, "HOME" if home else "CHAT")
            p.translate(0, 25)
            p.drawPixmap(0, 0, self.art.frame(size, self.devicePixelRatioF(), look, home))
            p.setPen(QPen(QColor("#345467"), 1))
            p.drawRect(QRectF(0.5, 0.5, w - 1, h - 1))
            factor = look.font_scale / 100
            if home:
                wordmark(p, QRectF(22, h * 0.29, w * 0.42, w * 0.06), look.accent)
                p.setFont(typeface(look, 13 * factor, display=True))
                width = min(w * 0.73, p.fontMetrics().horizontalAdvance("NEW CHAT") + 62)
                p.translate(20, h * 0.56)
                p.setPen(CLEAR)
                p.setBrush(QColor(look.accent))
                p.drawPolygon(polygon((4, 0), (width, 0), (width - 16, 29), (0, 29)))
                symbol(p, "new", QRectF(10, 5, 19, 19), INK)
                p.setPen(QColor(INK))
                p.drawText(
                    QRectF(36, 0, width - 45, 29),
                    Qt.AlignmentFlag.AlignVCenter,
                    p.fontMetrics().elidedText(
                        "NEW CHAT", Qt.TextElideMode.ElideRight, int(width - 51)
                    ),
                )
            else:
                p.translate(22, h * 0.29)
                slashes(p, QRectF(0, 0, 24, 14), look.accent)
                p.setPen(QColor(look.accent))
                p.setFont(typeface(look, 14 * factor, display=True))
                p.drawText(36, 13, "LYNX")
                p.setPen(QColor(ICE))
                p.setFont(typeface(look, 18 * factor))
                p.drawText(
                    QRectF(36, 19, w - 70, h * 0.6),
                    Qt.AlignmentFlag.AlignLeft,
                    "İyi günler.\nHow can I help?",
                )
            p.restore()


class AppearanceDialog(QDialog):
    preview_changed = Signal(object, QImage)

    def __init__(self, look: Appearance, image: QImage, parent: QWidget):
        super().__init__(parent)
        self.setFont(parent.font())
        self.setWindowTitle("Lynx Settings")
        self.setModal(True)
        self.resize(min(790, parent.width()), min(520, parent.height()))
        self.preview = Preview(look, image)
        self._updating = True
        self._refresh = QTimer(self)
        self._refresh.setSingleShot(True)
        self._refresh.setInterval(45)
        self._refresh.timeout.connect(self.refresh_preview)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 16, 24, 16)
        outer.setSpacing(10)
        self.heading = QLabel("APPEARANCE")
        self.heading.setFont(typeface(Appearance(), 20, display=True))
        outer.addWidget(self.heading)
        line = QFrame()
        line.setObjectName("accentLine")
        line.setFixedHeight(1)
        outer.addWidget(line)
        body = QHBoxLayout()
        body.setSpacing(26)
        outer.addLayout(body, 1)
        fields = QGridLayout()
        fields.setHorizontalSpacing(12)
        fields.setVerticalSpacing(10)
        fields.setColumnStretch(1, 1)
        body.addLayout(fields, 6)
        body.addWidget(self.preview, 5)

        def add(row: int, title: str, field: QWidget) -> None:
            label = QLabel(title)
            field.setAccessibleName(title)
            label.setBuddy(field)
            fields.addWidget(label, row, 0)
            fields.addWidget(field, row, 1, 1, 2)

        def combo() -> QComboBox:
            box = QComboBox()
            box.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            box.setMinimumContentsLength(11)
            box.currentIndexChanged.connect(self._changed)
            return box

        def font_picker(row: int, label: str, display: bool) -> QComboBox:
            box = combo()
            fallback = typeface(Appearance(), 16, display=display).family()
            weight = {"Orbitron": " Bold", "Oxanium": " Medium"}.get(fallback, "")
            box.addItem(f"Auto · {fallback}{weight}", "")
            for family in font_families():
                box.addItem(family, family)
            add(row, label, box)
            return box

        def slider(row: int, label: str, low: int, high: int) -> QSlider:
            control = QSlider(Qt.Orientation.Horizontal)
            control.setRange(low, high)
            control.setAccessibleName(label)
            caption = QLabel(label)
            caption.setBuddy(control)
            value = QLabel()
            value.setMinimumWidth(value.fontMetrics().horizontalAdvance("140%") + 5)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            control.valueChanged.connect(lambda n: value.setText(f"{n}%"))
            control.valueChanged.connect(self._changed)
            fields.addWidget(caption, row, 0)
            fields.addWidget(control, row, 1)
            fields.addWidget(value, row, 2)
            value.setText(f"{control.value()}%")
            return control

        self.display_font = font_picker(0, "Display font", True)
        self.chat_font = font_picker(1, "Chat font", False)
        self.size_slider = slider(2, "Text size", 80, 140)
        self.wallpaper = combo()
        default = "Cold Signal" if Appearance().wallpaper_path() == BUNDLED else "Profile image"
        self.wallpaper.addItem(f"Auto · {default}", "")
        self.wallpaper.addItem("Cold Signal (bundled)", "bundled")
        self.wallpaper.setAccessibleName("Wallpaper")
        self.browse = QPushButton("Browse…")
        self.browse.setAccessibleName("Choose a local wallpaper")
        self.browse.clicked.connect(self.choose_wallpaper)
        fields.addWidget(QLabel("Wallpaper"), 3, 0)
        fields.addWidget(self.wallpaper, 3, 1)
        fields.addWidget(self.browse, 3, 2)
        self.home_opacity = slider(4, "Home opacity", 0, 100)
        self.chat_opacity = slider(5, "Chat opacity", 0, 100)

        self.accent = QLineEdit()
        self.accent.setMaxLength(7)
        self.accent.setAccessibleName("Accent color in hexadecimal")
        self.accent.textChanged.connect(self._accent_changed)
        self.swatch = QPushButton("Pick…")
        self.swatch.setAccessibleName("Choose accent color")
        self.swatch.clicked.connect(self.choose_accent)
        fields.addWidget(QLabel("Accent color"), 6, 0)
        fields.addWidget(self.accent, 6, 1)
        fields.addWidget(self.swatch, 6, 2)
        self.motion = QCheckBox("Reduce motion")
        self.motion.toggled.connect(self._changed)
        fields.addWidget(self.motion, 7, 1, 1, 2)
        self.notice = QLabel()
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setStyleSheet("color: #FFBC9D")
        self.notice.setWordWrap(True)
        self.notice.setFixedHeight(38)
        fields.addWidget(self.notice, 8, 0, 1, 3)
        buttons = QHBoxLayout()
        outer.addLayout(buttons)
        self.defaults = QPushButton("Restore Defaults")
        self.defaults.clicked.connect(lambda: self.set_value(Appearance()))
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        self.apply = QPushButton("Apply")
        self.apply.setDefault(True)
        self.apply.clicked.connect(self.accept)
        buttons.addWidget(self.defaults)
        buttons.addStretch()
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.apply)
        self.set_value(look)

    def set_value(self, look: Appearance) -> None:
        self._updating = True
        for picker, family in (
            (self.display_font, look.display_font),
            (self.chat_font, look.chat_font),
        ):
            if family and picker.findData(family) < 0:
                picker.addItem(f"{family} (unavailable)", family)
            picker.setCurrentIndex(picker.findData(family))
        self.size_slider.setValue(look.font_scale)
        self._select_wallpaper(look.wallpaper)
        self.home_opacity.setValue(look.home_opacity)
        self.chat_opacity.setValue(look.chat_opacity)
        self.accent.setText(look.accent)
        self.motion.setChecked(look.reduced_motion)
        self._updating = False
        self.refresh_preview()

    def _select_wallpaper(self, value: str) -> None:
        if self.wallpaper.findData(value) < 0:
            if self.wallpaper.count() > 2:
                self.wallpaper.removeItem(2)
            self.wallpaper.addItem(Path(value).name, value)
        self.wallpaper.setCurrentIndex(self.wallpaper.findData(value))

    def choose_wallpaper(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose a local wallpaper",
            str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not path:
            return
        decoded = load_artwork(Path(path))
        if decoded.isNull():
            self.notice.setText("Cannot use this image. Choose another local file.")
            return
        self.preview.art.select(Path(path), decoded)
        self._select_wallpaper(path)
        self.refresh_preview()

    def choose_accent(self) -> None:
        color = QColorDialog.getColor(QColor(self.preview.look.accent), self, "Accent color")
        if color.isValid():
            self.accent.setText(color.name().upper())

    def _changed(self) -> None:
        if not self._updating:
            self._refresh.start()

    def _accent_changed(self) -> None:
        self.apply.setEnabled(readable_accent(self.accent.text()))
        self._changed()

    def value(self) -> Appearance:
        return Appearance(
            display_font=self.display_font.currentData(),
            chat_font=self.chat_font.currentData(),
            font_scale=self.size_slider.value(),
            wallpaper=self.wallpaper.currentData(),
            home_opacity=self.home_opacity.value(),
            chat_opacity=self.chat_opacity.value(),
            accent=self.accent.text().upper(),
            reduced_motion=self.motion.isChecked(),
        )

    def refresh_preview(self) -> None:
        self._refresh.stop()
        look = self.value()
        valid = readable_accent(look.accent)
        self.apply.setEnabled(valid)
        if not valid:
            self.notice.setText("Choose a lighter accent in #RRGGBB format.")
            return
        self.preview.look = look
        self.preview.art.select(look.wallpaper_path())
        self.preview.update()
        message = (
            "Image unavailable. Using a dark gradient."
            if self.preview.art.image.isNull()
            else ""
        )
        self.notice.setText(message)
        self.heading.setStyleSheet(f"color: {look.accent}")
        self.swatch.setStyleSheet(f"background: {look.accent}; color: {INK};")
        self.preview_changed.emit(look, self.preview.art.image)

    def accept(self) -> None:
        self.refresh_preview()
        if not self.apply.isEnabled():
            return
        try:
            save_appearance(self.value())
        except (OSError, ValueError):
            self.notice.setText("Could not save appearance. Check the settings file.")
            return
        super().accept()

    def done(self, result: int) -> None:
        self._refresh.stop()
        super().done(result)
