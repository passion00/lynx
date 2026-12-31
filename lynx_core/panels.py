"""Embedded navigation, commands, and local file selection without nested event loops."""

from __future__ import annotations

import os
from collections.abc import Callable
from html import unescape
from itertools import islice
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QScrollArea,
    QStackedWidget, QTextEdit, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from lynx_core.permission_manager import PermissionKind, get_permission_manager


def note(text: str = "") -> QLabel:
    widget = QLabel()
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    widget.setText(text)
    return widget


def button(text: str, action: Callable) -> QPushButton:
    widget = QPushButton(text)
    widget.clicked.connect(action)
    return widget


def scroll(content: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setWidget(content)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return area


class Panel(QWidget):
    """An inline page whose owner handles its result after restoring navigation."""

    finished = Signal(int)
    initial_focus: QWidget | None = None
    persistent = False
    _host: QScrollArea | None = None

    def mount(self, container: QWidget) -> QScrollArea:
        """Move a retained panel's scroll area with its viewport and event filter intact."""
        host = self._host
        if host is None:
            host = scroll(self)
            if self.persistent:
                self._host = host
        owner = host.parentWidget()
        if owner is not container:
            if owner and owner.layout() and owner.layout().indexOf(host) >= 0:
                owner.layout().removeWidget(host)
            container.layout().addWidget(host, 1)
        return host

    def done(self, result: int) -> None:
        self.finished.emit(result)

    def accept(self) -> None:
        self.done(1)

    def reject(self) -> None:
        self.done(0)

    def closeEvent(self, event) -> None:
        event.accept()
        self.reject()


class Pages(QStackedWidget):
    def __init__(self, root: QWidget):
        super().__init__()
        self.addWidget(root)
        self.panels: list[Panel] = []
        self._focus: list[QWidget | None] = []
        self._retained: dict[Panel, QWidget] = {}

    @property
    def current(self) -> Panel | None:
        return self.panels[-1] if self.panels else None

    def present(self, panel: Panel) -> None:
        if panel in self.panels:
            return
        self._focus.append(QApplication.focusWidget())
        frame = self._retained.get(panel)
        if frame is None:
            frame = QWidget(self)
            frame.setObjectName("panelFrame")
            layout = QVBoxLayout(frame)
            layout.setContentsMargins(14, 6, 14, 12)
            header = QHBoxLayout()
            back = button("‹  Back", panel.reject)
            header.addWidget(back)
            title = note(panel.windowTitle().upper())
            title.setObjectName("pageHeading")
            header.addWidget(title, 1)
            layout.addLayout(header)
            if panel.persistent:
                self._retained[panel] = frame
        host = panel.mount(frame)
        self.panels.append(panel)
        self.addWidget(frame)
        self.setCurrentWidget(frame)
        panel.finished.connect(self._pop)
        host.show()
        panel.show()
        (panel.initial_focus or frame.findChild(QPushButton)).setFocus()

    def _pop(self, result: int) -> None:
        panel = self.current
        if not panel or panel != self.sender():
            return
        panel.finished.disconnect(self._pop)
        self.panels.pop()
        frame = self.currentWidget()
        self.setCurrentIndex(self.count() - 2)
        self.removeWidget(frame)
        # removeWidget hides a frame but keeps it owned by this session.
        # Do not pull a live panel out of a viewport pending deferred deletion.
        if not panel.persistent:
            frame.deleteLater()
        focus = self._focus.pop()
        if (focus and isValid(focus) and focus.window() is self.window()
                and focus.isVisible() and focus.isEnabled()):
            focus.setFocus()

    def back(self) -> bool:
        if not self.current:
            return False
        self.current.reject()
        return True

    def clear_panels(self) -> None:
        while self.current:
            self.back()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and self.back():
            event.accept()
            return
        super().keyPressEvent(event)


def pages_of(widget: QWidget) -> Pages:
    while widget:
        if isinstance(widget, Pages):
            return widget
        if isinstance(getattr(widget, "pages", None), Pages):
            return widget.pages
        widget = widget.parentWidget()
    raise RuntimeError("Embedded pages require a navigation host.")


def present(owner: QWidget, panel: Panel, accepted: Callable | None = None) -> None:
    pages_of(owner).present(panel)
    if accepted:
        panel.finished.connect(lambda result: accepted() if result else None)


class InlineInteraction(QObject):
    """Keep even Qt's default edit menus and transient hints inside the shell."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.window = window
        self.hint = note()
        self.hint.setObjectName("hint")
        self.hint.setParent(window)
        self.hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hint.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.clear)
        QApplication.instance().installEventFilter(self)

    def clear(self) -> None:
        self.timer.stop()
        self.hint.hide()
        self.hint.clear()

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Leave):
            if self.timer.isActive():
                self.clear()
        if kind not in (QEvent.Type.ToolTip, QEvent.Type.ContextMenu):
            return False
        if not isinstance(watched, QWidget) or watched.window() is not self.window:
            return False
        self.clear()
        if watched.isVisible() and watched.isEnabled():
            if kind == QEvent.Type.ToolTip:
                self._describe(watched, event.globalPos())
            else:
                self._edit(watched)
        event.accept()
        return True

    def _describe(self, target: QWidget, position: QPoint) -> None:
        text = ""
        while target and not text:
            if isinstance(target, QListWidget):
                item = target.itemAt(target.viewport().mapFromGlobal(position))
                if item:
                    text = item.toolTip()
            text = text or target.toolTip()
            target = target.parentWidget()
        if not text:
            return
        point = self.window.mapFromGlobal(position)
        self.hint.setMaximumWidth(min(460, self.window.width() - 20))
        self.hint.setText(unescape(text.removeprefix("<qt>").removesuffix("</qt>")))
        self.hint.adjustSize()
        x = min(point.x() + 10, self.window.width() - self.hint.width() - 6)
        y = point.y() + 18
        if y + self.hint.height() > self.window.height():
            y = point.y() - self.hint.height() - 8
        self.hint.move(max(6, x), max(6, y))
        self.hint.show()
        self.hint.raise_()
        self.timer.start(7000)

    def _edit(self, target: QWidget) -> None:
        while target and not isinstance(target, (QLineEdit, QPlainTextEdit, QTextEdit)):
            target = target.parentWidget()
        if not target:
            return
        if isinstance(target, QLineEdit) and target.echoMode() != QLineEdit.EchoMode.Normal:
            return
        panel = Panel()
        panel.setWindowTitle("Edit text")
        layout = QVBoxLayout(panel)
        bounds = None
        if isinstance(target, QLineEdit):
            selected = target.hasSelectedText()
            if selected:
                # QLineEdit loses selection when the menu page takes focus.
                bounds = target.selectionStart(), target.selectionEnd()
        else:
            selected = target.textCursor().hasSelection()
        entries = [("Select all", target.selectAll)]
        if selected:
            entries.append(("Copy", target.copy))
        if not target.isReadOnly():
            if selected:
                entries.append(("Cut", target.cut))
            entries.extend((("Paste", target.paste), ("Undo", target.undo), ("Redo", target.redo)))

        def apply(callback: Callable) -> None:
            panel.accept()
            if isValid(target) and target.isVisible() and target.isEnabled():
                target.setFocus()
                if bounds:
                    target.setSelection(bounds[0], bounds[1] - bounds[0])
                callback()

        for title, action in entries:
            layout.addWidget(button(title, lambda checked=False, command=action: apply(command)))
        layout.addStretch()
        present(target, panel)


class Prompt(Panel):
    """Confirmation or text entry with a safe initial focus for destructive actions."""

    def __init__(self, title: str, message: str, confirm: str, value: str | None = None):
        super().__init__()
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        layout.addStretch()
        layout.addWidget(note(message))
        self.entry = QLineEdit(value or "")
        self.entry.setAccessibleName(message)
        self.entry.returnPressed.connect(self.accept)
        if value is None:
            self.entry.hide()
        self.entry.selectAll()
        layout.addWidget(self.entry)
        row = QHBoxLayout()
        row.addStretch()
        self.cancel = button("Cancel", self.reject)
        self.confirm = button(confirm, self.accept)
        row.addWidget(self.cancel)
        row.addWidget(self.confirm)
        layout.addLayout(row)
        layout.addStretch()
        self.initial_focus = self.entry if value is not None else self.cancel

    def accept(self) -> None:
        if self.entry.isHidden() or self.entry.text().strip():
            super().accept()


class Choice(QComboBox):
    """Keep mouse and keyboard choices inside the main window, even at high DPI."""

    def setEditable(self, editable: bool) -> None:
        super().setEditable(editable)
        if editable:
            self.setCompleter(None)

    def showPopup(self) -> None:
        panel = Panel()
        panel.setWindowTitle(self.accessibleName() or "Select an option")
        layout = QVBoxLayout(panel)
        choices = QListWidget()
        choices.addItems([self.itemText(i) for i in range(self.count())])
        choices.setCurrentRow(self.currentIndex())
        choices.itemClicked.connect(panel.accept)
        choices.itemActivated.connect(panel.accept)
        layout.addWidget(choices)
        panel.initial_focus = choices
        present(self, panel, lambda: self.setCurrentIndex(choices.currentRow()))


class PathPicker(Panel):
    """Bounded, non-persistent local browser. The consumer rechecks each chosen path."""

    _ASSETS = {"models": ".gguf", "voices": ".onnx"}

    def __init__(self, title: str, *, folder: bool = False, multiple: bool = False,
                 archive: bool = False, backups: Path | None = None, asset: str = ""):
        super().__init__()
        self.setWindowTitle(title)
        self.folder = folder
        self.archive = archive
        self.backups = backups if archive else None
        self.paths: list[str] = []
        self.directory = Path.home()
        self.manager = get_permission_manager()
        self.asset = asset
        self.shared = None
        if asset in self._ASSETS and self.manager.session:
            shared = self.manager.session.root / asset
            if self.manager.permits_asset(shared, asset) and shared.is_dir() and not shared.is_symlink():
                self.shared = shared
        self.path = QLineEdit()
        self.path.setAccessibleName("Full local path")
        self.path.returnPressed.connect(self.open_path)
        self.initial_focus = self.path
        self.items = QListWidget()
        self.items.setAccessibleName("Files and folders")
        if multiple:
            self.items.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.items.itemActivated.connect(self.activate)
        self.items.itemSelectionChanged.connect(self.selection)
        self.notice = note()
        row = QHBoxLayout()
        row.addWidget(button("Parent", lambda: self.populate(self.directory.parent)))
        if self.backups and self.backups.is_dir():
            row.addWidget(button("Lynx backups", lambda: self.populate(self.backups)))
        if self.shared:
            row.addWidget(button("Shared " + asset, lambda: self.populate(self.shared)))
        row.addWidget(self.path, 1)
        row.addWidget(button("Open", self.open_path))
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(self.items, 1)
        layout.addWidget(self.notice)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(button("Cancel", self.reject))
        self.choose = button("Choose folder" if folder else "Choose", self.accept)
        actions.addWidget(self.choose)
        layout.addLayout(actions)
        self.populate(self.directory)

    def populate(self, path: Path) -> None:
        try:
            self._check(path)
            names = []
            with os.scandir(path) as entries:
                for entry in islice(entries, 1025):
                    if entry.is_symlink():
                        continue
                    directory = entry.is_dir(follow_symlinks=False)
                    if self.asset and not directory and Path(entry.name).suffix.lower() != self._ASSETS[self.asset]:
                        continue
                    if self.shared and path.is_relative_to(self.shared):
                        if not self.manager.permits_asset(Path(entry.path), self.asset):
                            continue
                    elif self.archive and not directory:
                        if not entry.name.lower().endswith(".lynx"):
                            continue
                    elif path == self.backups or not self.manager.is_read_path_permitted(entry.path):
                        continue
                    names.append((directory, entry.name))
        except (OSError, RuntimeError, ValueError):
            self.notice.setText("Cannot open this folder. Check the path and permissions.")
            return
        self.items.clear()
        self.directory = path
        self.path.setText(str(path))
        self.path.selectAll()
        for directory, name in sorted(names, key=lambda pair: (not pair[0], pair[1].casefold())):
            if directory or not self.folder:
                item = QListWidgetItem(name + ("/" if directory else ""))
                item.setData(Qt.ItemDataRole.UserRole, str(path / name))
                self.items.addItem(item)
        self.notice.setText("Enter the full path for items outside this limited listing.")

    def _check(self, path: Path) -> None:
        if not path.is_absolute() or path.resolve() != path:
            raise ValueError
        if self.asset:
            if not self.manager.permits_asset(path, self.asset):
                raise ValueError
            if not path.is_dir() and path.suffix.lower() != self._ASSETS[self.asset]:
                raise ValueError
            if self.shared and path.is_relative_to(self.shared):
                return
        if self.archive:
            # Restore is available before unlock. No plaintext audit record.
            if not (path.is_dir() and (path == self.backups or self.manager.is_read_path_permitted(path))
                    or path.suffix.lower() == ".lynx" and path.is_file()):
                raise ValueError
        elif not self.manager.check(PermissionKind.READ, path, "choose_path").allowed:
            raise ValueError

    def activate(self, item: QListWidgetItem) -> None:
        self.path.setText(item.data(Qt.ItemDataRole.UserRole))
        self.open_path()

    def open_path(self) -> None:
        try:
            path = Path(self.path.text()).expanduser()
            self._check(path)
            if path.is_dir():
                self.populate(path)
            else:
                self.accept()
        except (OSError, RuntimeError, ValueError):
            self.notice.setText("Choose an accessible local path without links.")

    def selection(self) -> None:
        if items := self.items.selectedItems():
            self.path.setText(items[0].data(Qt.ItemDataRole.UserRole))

    def accept(self) -> None:
        selected = [item.data(Qt.ItemDataRole.UserRole) for item in self.items.selectedItems()]
        paths = selected if self.path.text() in selected else [self.path.text()]
        try:
            self.paths = []
            for name in paths:
                path = Path(name).expanduser()
                self._check(path)
                if not self.folder and path.is_dir() and len(paths) == 1:
                    self.populate(path)
                    return
                if not (path.is_dir() if self.folder else path.is_file()):
                    raise ValueError
                self.paths.append(str(path))
        except (OSError, RuntimeError, ValueError):
            self.notice.setText("Choose an accessible local path without links.")
            return
        super().accept()


class SettingsPage(Panel):
    """One category at a time, with rollback when leaving a live preview."""

    categories = (
        "General", "Appearance", "Model & reasoning", "Server", "Voice", "Memory",
        "Memory Manager", "Sources", "Files & permissions", "Privacy & security",
        "Diagnostics", "About",
    )

    def __init__(self, factory: Callable[[str], Panel], category: str = "General"):
        super().__init__()
        self.setWindowTitle("Settings")
        self._factory = factory
        self.content: Panel | None = None
        self.list = QListWidget()
        self.list.setObjectName("categories")
        self.list.setAccessibleName("Settings categories")
        self.list.setFixedWidth(max(self.fontMetrics().horizontalAdvance(item)
                                    for item in self.categories) + 44)
        self.list.addItems(self.categories)
        self.initial_focus = self.list
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.list)
        self.pane: QScrollArea | None = None
        self.list.currentTextChanged.connect(self.select)
        self.list.setCurrentRow(self.categories.index(category))

    def _detach(self, cancel: bool) -> None:
        content = self.content
        if content is None:
            return
        self.content = None
        content.finished.disconnect(self._finish)
        pane, self.pane = self.pane, None
        pane.hide()
        self.layout().removeWidget(pane)
        if cancel:
            content.reject()
        if content.persistent:
            # Return the whole scroll area to the current navigation host.
            # Its viewport remains the sole owner of the embedded panel.
            pane.setParent(pages_of(self))
        else:
            pane.deleteLater()

    def select(self, name: str) -> None:
        self._detach(True)
        self.content = self._factory(name)
        self.content.finished.connect(self._finish)
        self.pane = self.content.mount(self)
        self.pane.show()
        self.content.show()

    def _finish(self, result: int) -> None:
        self._detach(False)
        super().done(result)

    def reject(self) -> None:
        self._detach(True)
        super().reject()
