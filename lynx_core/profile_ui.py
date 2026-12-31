"""One desktop shell. Only an authenticated, live session may own a private view."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QThread, QTimer, Slot
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QPushButton, QStackedWidget,
    QVBoxLayout, QWidget,
)

from lynx_core import __version__
from lynx_core.appearance import ACCENT, BUNDLED, Appearance
from lynx_core.cold_signal import Artwork, typeface, wordmark
from lynx_core.desktop import style_sheet
from lynx_core.panels import Choice, InlineInteraction, Pages, Panel, PathPicker, button, note, present
from lynx_core.profile_storage import DB_ERRORS, Profile, ProfileError, ProfileSession
from lynx_core.profiles import ProfileStore


LOSS = ("If you lose this password, you permanently lose access. Lynx cannot recover it. "
        "Use a long, unique password and keep it safe.")
OPEN = "An unprotected profile can be reopened freely by anyone with access to these files."


class StorageJob(QThread):
    """Run password derivation and potentially large snapshots outside the GUI thread."""

    def __init__(self, parent: QWidget, work: Callable):
        super().__init__(parent)
        self.work = work
        self.result = None
        self.message = ""

    def run(self) -> None:
        try:
            self.result = self.work()
        except ProfileError as error:
            self.message = str(error)
        except Exception:
            self.message = "Could not complete this operation. Check local storage and retry."
        finally:
            self.work = None


def _lock_icon() -> QIcon:
    canvas = QPixmap(40, 40)
    canvas.fill(Qt.GlobalColor.transparent)
    canvas.setDevicePixelRatio(2)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(ACCENT), 1.6))
    painter.drawArc(QRectF(6, 3, 8, 11), 0, 180 * 16)
    painter.drawRoundedRect(QRectF(4, 8.5, 12, 9), 1.5, 1.5)
    painter.drawLine(10, 12, 10, 14)
    painter.end()
    return QIcon(canvas)


def _window_icon(restore: bool) -> QIcon:
    """Draw both window states even when the system font lacks fullscreen symbols."""
    canvas = QPixmap(40, 40)
    canvas.fill(Qt.GlobalColor.transparent)
    canvas.setDevicePixelRatio(2)
    painter = QPainter(canvas)
    painter.setPen(QPen(QColor("#E6F5FA"), 1.5))
    if restore:
        painter.drawRect(3, 7, 10, 10)
        painter.drawLine(7, 3, 17, 3)
        painter.drawLine(7, 3, 7, 6)
        painter.drawLine(17, 3, 17, 13)
        painter.drawLine(17, 13, 14, 13)
    else:
        for x, dx in ((3, 4), (17, -4)):
            for y, dy in ((3, 4), (17, -4)):
                painter.drawLine(x, y, x + dx, y)
                painter.drawLine(x, y, x, y + dy)
    painter.end()
    return QIcon(canvas)


class ProfilePicker(QWidget):
    """The picker uses only the built-in wallpaper, fonts and public names."""

    def __init__(self, shell: ProfileWindow):
        super().__init__()
        self.shell = shell
        self.art = Artwork()
        self.art.select(BUNDLED)
        self.mark = QWidget(self)
        self.mark.setFixedHeight(64)
        self.mark.setAccessibleName("Lynx")
        self.title = QLabel("SELECT PROFILE")
        self.title.setFont(typeface(Appearance(), 16, display=True))
        self.title.setStyleSheet(f"color: {ACCENT}")
        self.names = QListWidget()
        self.names.setObjectName("profiles")
        self.names.setAccessibleName("Local profiles")
        self.names.setMinimumHeight(48)
        self.names.setIconSize(QSize(18, 18))
        self.names.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.names.itemClicked.connect(self.select)
        self.names.itemActivated.connect(self.select)
        self.create = button("Create Profile", lambda: shell.open_form("Create Profile"))
        self.create.setDefault(True)
        self.adopt = button("Adopt existing Lynx data", lambda: shell.open_form("Adopt"))
        self.guest = button("Guest", shell.guest)
        self.guest.setToolTip("Temporary session. History disappears on lock or exit.")
        self.restore = button("Restore…", lambda: shell.open_form("Restore"))
        self.exit = button("Exit", shell.request_exit)
        self.notice = note()
        self.notice.setStyleSheet("color: #FFE3BD")
        column = QVBoxLayout()
        column.setSpacing(10)
        column.addWidget(self.mark)
        column.addWidget(self.title)
        column.addWidget(self.names, 1)
        column.addWidget(self.notice)
        column.addWidget(self.adopt)
        column.addWidget(self.create)
        row = QHBoxLayout()
        for widget in (self.guest, self.restore, self.exit):
            row.addWidget(widget)
        column.addLayout(row)
        self.menu = QWidget()
        self.menu.setLayout(column)
        self.menu.setMaximumSize(400, 480)
        self.menu.setMinimumWidth(320)
        layout = QHBoxLayout(self)
        layout.addStretch(1)
        layout.addWidget(self.menu, 6, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(4)

    def refresh(self, message: str = "", selected: Profile | None = None) -> None:
        self.names.clear()
        try:
            profiles = self.shell.store.list_profiles()
            self.adopt.setVisible(not profiles and self.shell.store.has_legacy())
            if self.shell.store.damaged:
                message = "Some profiles are damaged. Keep the originals and restore a verified backup."
        except ProfileError as error:
            profiles = []
            self.adopt.hide()
            message = str(error)
        icon = _lock_icon()
        row = 0
        for index, profile in enumerate(profiles):
            item = QListWidgetItem(profile.name)
            item.setData(Qt.ItemDataRole.UserRole, profile)
            if profile.protected:
                item.setIcon(icon)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, profile.name + ", password required")
            self.names.addItem(item)
            if selected and selected.identifier == profile.identifier:
                row = index
        self.names.setVisible(bool(profiles))
        self.names.setCurrentRow(row)
        self.names.setMaximumHeight(max(42, 39 * len(profiles)))
        self.title.setText("SELECT PROFILE" if profiles else "LOCAL PROFILES")
        self.message(message)
        self.focus_menu()

    def message(self, text: str) -> None:
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def focus_menu(self) -> None:
        (self.names if self.names.count() else self.create).setFocus()

    def select(self, item: QListWidgetItem) -> None:
        if self.shell.busy or self.shell.pages.current:
            return
        profile = item.data(Qt.ItemDataRole.UserRole)
        if profile.protected:
            self.shell.open_form("Unlock", profile)
        else:
            self.shell.unlock(profile, "", self.message)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self.art.frame(self.size(), self.devicePixelRatioF(), Appearance(), True))
        origin = self.mark.mapTo(self, self.mark.rect().topLeft())
        wordmark(painter, QRectF(origin.x(), origin.y() + 4, 222, 33), ACCENT)
        painter.end()


def _secret(label: str) -> QLineEdit:
    entry = QLineEdit()
    entry.setAccessibleName(label)
    entry.setEchoMode(QLineEdit.EchoMode.Password)
    entry.setInputMethodHints(Qt.InputMethodHint.ImhHiddenText | Qt.InputMethodHint.ImhNoPredictiveText)
    entry.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
    return entry


class ProfileForm(Panel):
    """Shared inline identity forms. Secret inputs are cleared on submit and Back."""

    def __init__(self, shell: ProfileWindow, action: str, profile: Profile | None):
        super().__init__()
        self.shell = shell
        self.action = action
        self.profile = profile
        self.setWindowTitle(action)
        layout = QVBoxLayout(self)
        layout.addStretch()
        body = QWidget()
        body.setObjectName("profileForm")
        body.setMaximumWidth(540)
        content = QVBoxLayout(body)
        content.setContentsMargins(20, 18, 20, 18)
        content.setSpacing(12)
        heading = note(profile.name if profile else action)
        heading.setFont(typeface(Appearance(), 22, display=True))
        heading.setStyleSheet(f"color: {ACCENT}")
        content.addWidget(heading)
        creating = action in ("Create Profile", "Adopt")
        self.protection_requested = False
        self.name = QLineEdit(profile.name if action == "Rename" else "")
        self.password = _secret("Current password")
        self.new = _secret("New password")
        self.confirm = _secret("Confirm password")
        self.original = _secret("Original backup password")
        self.different = QCheckBox("I changed the password since adoption")
        self.path = QLineEdit()
        self.path.setPlaceholderText("/folder/backup.lynx")
        self.testing = QCheckBox("Designate as a Testing profile with a Reset option")
        self.consent = QCheckBox("I understand and confirm permanent deletion")
        self.keep_legacy = (action in ("Create Profile", "Restore")
                            and not shell.picker.adopt.isHidden())
        self.fields = QFormLayout()
        self.fields.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.fields.setVerticalSpacing(10)
        self.fields.setHorizontalSpacing(16)

        def field(label: str, entry: QLineEdit) -> None:
            self.fields.addRow(label, entry)
            entry.setMinimumHeight(34)
            entry.setAccessibleName(label)
            entry.returnPressed.connect(self.submit)
            if self.initial_focus is None:
                self.initial_focus = entry

        if action == "Adopt":
            content.addWidget(note(
                "Review the previous installation before copying it. The old client saved notes "
                "in its project’s playground, even with a separate data folder. If Lynx moved, "
                "enter the old project folder and review again. Originals remain in plaintext."
            ))
        if action in ("Adopt", "Clean up originals"):
            self.project = QLineEdit()
            self.project.setPlaceholderText("Old project folder, if Lynx moved")
            self.project.setAccessibleName("Original project folder")
            content.addWidget(self.project)
        if action == "Adopt":
            self.review = None
            self.review_button = button("Review inventory", self.preview)
            self.project.returnPressed.connect(self.preview)
            self.project.textChanged.connect(self.invalidate_inventory)
            self.inventory_label = note()
            self.inventory_items = QListWidget()
            self.inventory_items.setAccessibleName("Legacy file inventory")
            self.inventory_items.setFixedHeight(108)
            self.playground = Choice()
            self.playground.setAccessibleName("Original playground")
            self.playground.setMinimumContentsLength(12)
            self.playground.setSizeAdjustPolicy(Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.omit = QCheckBox("Leave out all playground files")
            self.omit.toggled.connect(self.omit_changed)
            for widget in (self.review_button, self.inventory_label, self.inventory_items, self.playground):
                content.addWidget(widget)
            content.addWidget(self.omit)
            self.consent.setText("I checked for missing notes. Allow a partial import without cleanup")
            self.playground.currentIndexChanged.connect(self.inventory_choice_changed)
            content.addWidget(self.consent)
            content.addWidget(note(
                "Shared models, voices, backups and external documents stay separate. "
                "Lynx verifies the profile and migration backup before activation."
            ))
        if self.keep_legacy:
            content.addWidget(note(
                "Existing Lynx data was found. Adoption is available only before the first profile. "
                "Go Back and choose Adopt to bring it in. Continuing here leaves the old files "
                "in plaintext and closes the adoption option for this folder."
            ))
            self.consent.setText("Leave existing data separate and skip adoption")
            content.addWidget(self.consent)
        if action == "Restore":
            content.addWidget(note("Restore a .lynx backup under a new name. Existing profiles stay intact."))
        if action == "Backup":
            content.addWidget(note(
                "Choose a new .lynx file. Keep the current password for this snapshot, "
                "even after a password change. External original documents are excluded."
            ))
            if not profile.protected:
                content.addWidget(note(OPEN + " This applies to its backup too."))
        if action in ("Backup", "Restore"):
            field("Backup file", self.path)
            self.fields.addRow(button("Browse…", self.browse))
        if creating or action in ("Rename", "Restore"):
            field("Profile name", self.name)
        if profile and profile.protected:
            field("Password", self.password)
        elif action == "Restore":
            field("Backup password, if set", self.password)
        if action == "Clean up originals" and profile.protected:
            self.fields.addRow(self.different)
            field("Original backup password, if set", self.original)
            self.original.setEnabled(False)
            self.different.toggled.connect(self.original.setEnabled)
        if creating or action == "Change password":
            field("Optional password" if creating else "New password", self.new)
            field("Confirm password", self.confirm)
        content.addLayout(self.fields)
        if creating:
            content.addWidget(note("Leave the password blank for no protection. " + OPEN))
            self.unprotected = QCheckBox("Use no password for this profile and its backups")
            self.unprotected.hide()
            content.addWidget(self.unprotected)
            self.new.textChanged.connect(self.protection_changed)
            self.confirm.textChanged.connect(self.protection_changed)
            if action != "Adopt":
                content.addWidget(self.testing)
        if creating or action == "Change password":
            content.addWidget(note(LOSS))
        if action == "Change password":
            content.addWidget(note("Old copies and backups keep their previous protection."))
        if action in ("Reset", "Clean up originals"):
            content.addWidget(note(
                "Erase all conversations, memories, indexes, notes and settings in this Testing "
                "profile. The profile identity, password and separate backups stay intact."
                if action == "Reset" else
                "Remove the verified original legacy files. Check your imported history and "
                "backup first. This cannot securely erase copies, other backups or system snapshots."
            ))
            content.addWidget(self.consent)
        if action in ("Reset", "Rename", "Change password"):
            content.addWidget(note("Lynx will lock this session to apply the change."))
        self.notice = note()
        self.notice.setStyleSheet("color: #FFBC9D")
        self.notice.hide()
        content.addWidget(self.notice)
        actions = QHBoxLayout()
        actions.addStretch()
        self.cancel = button("Cancel", self.reject)
        self.apply = button(action, self.submit)
        if action not in ("Reset", "Clean up originals"):
            self.apply.setDefault(True)
        actions.addWidget(self.cancel)
        actions.addWidget(self.apply)
        content.addLayout(actions)
        center = QHBoxLayout()
        center.addStretch(1)
        center.addWidget(body, 10)
        center.addStretch(1)
        layout.addLayout(center)
        layout.addStretch()
        for field_widget in (self.name, self.path, self.password, self.new, self.confirm,
                             self.testing, self.consent, self.original, self.different):
            if field_widget.parent() is None:
                field_widget.setParent(self)
                field_widget.hide()
        self.initial_focus = self.initial_focus or self.cancel
        if action == "Adopt":
            self.preview()

    def invalidate_inventory(self) -> None:
        self.review = None
        self.clear_secrets()
        self.unprotected.setChecked(False)
        self.inventory_items.clear()
        self.playground.clear()
        self.playground.hide()
        self.omit.setChecked(False)
        self.omit.hide()
        self.consent.setChecked(False)
        self.consent.hide()
        self.inventory_label.setText("Review the inventory again before adopting.")

    def omit_changed(self, omitted: bool) -> None:
        self.playground.setEnabled(not omitted)
        if self.playground.count():
            self.playground.setCurrentIndex(0)
        self.inventory_choice_changed()

    def inventory_choice_changed(self) -> None:
        self.consent.setChecked(False)
        self.unprotected.setChecked(False)

    def project_root(self) -> Path | None:
        text = self.project.text().strip()
        return Path(text) if text else None

    def preview(self) -> None:
        self.invalidate_inventory()
        self.notice.hide()
        try:
            review = self.shell.store.legacy_inventory(project_root=self.project_root())
        except ProfileError as error:
            self.error(str(error))
            return
        self.review = review
        self.inventory_items.addItems([
            f"{item.path}  ·  {item.stamp[2]} bytes" if len(item.stamp) > 2 else f"{item.path}  ·  SQLite locks"
            for item in review.files
        ])
        description = f"{len(review.files)} files found. "
        self.omit.setVisible(bool(review.playgrounds or review.unavailable))
        if review.needs_choice:
            description += ("Choose one verified location or leave out all playground files. "
                            "Suggestions and partial imports cannot be cleaned up. ")
            if review.unavailable:
                description += "A possible playground is unsafe or unreadable and cannot be selected. "
            self.playground.addItem("Choose a playground…", "")
            for root in review.playgrounds:
                count = sum(item.path.is_relative_to(root) for item in review.files)
                label = {"project": "Project", "data": "Project data", "identified": "Old project",
                         "suggested": "Suggestion only"}[review.origin(root)]
                self.playground.addItem(f"{label}  ·  {root}  ·  {count} files", str(root))
            self.playground.setVisible(bool(review.playgrounds))
        elif review.playgrounds:
            description += f"Playground at {review.playgrounds[0]}"
        else:
            description += "No playground found. Check the old project location if you saved notes."
        if ("permission_audit.jsonl" in review.names
                and not any(name.startswith("playground/") for name in review.names)):
            self.consent.show()
            description += (" No notes listed. If the old audit suggests missing notes, continuing "
                            "without them needs confirmation and disables cleanup.")
        self.inventory_label.setText(description)

    def browse(self) -> None:
        picker = PathPicker("Select backup" if self.action == "Restore" else "Choose backup folder",
                            folder=self.action == "Backup", archive=True,
                            backups=self.shell.store.root / "backups")

        def selected() -> None:
            path = Path(picker.paths[0])
            self.path.setText(str(path if self.action == "Restore" else path / "backup.lynx"))

        present(self, picker, selected)

    def protection_changed(self, text: str) -> None:
        # Remember only the user's intent, scoped to this form. Empty
        # fields after a failed operation never constitute an opt-out.
        if text:
            self.protection_requested = True
            self.unprotected.setChecked(False)
        self.unprotected.setVisible(
            self.protection_requested and not self.new.text() and not self.confirm.text()
        )

    def clear_secrets(self) -> None:
        for entry in (self.password, self.new, self.confirm, self.original):
            entry.setText("")  # Discard the edit history too.

    def done(self, result: int) -> None:
        self.clear_secrets()
        super().done(result)

    def error(self, text: str) -> None:
        message = text
        if self.action in ("Adopt", "Create Profile"):
            self.clear_secrets()
            self.unprotected.setChecked(False)
            if self.protection_requested:
                message += " Re-enter and confirm your password, or choose to continue without one."
        self.notice.setText(message)
        self.notice.show()
        if self.action == "Adopt":
            from lynx_core.legacy_profile import MISSING_NOTES

            if text == MISSING_NOTES:
                self.consent.show()
                self.consent.setFocus()
                return
        (self.password if self.password.isVisible() else self.initial_focus).setFocus()

    def submit(self) -> None:
        if self.shell.busy:
            return
        if self.action == "Adopt":
            if self.review is None:
                self.preview()
                return
            if self.review.needs_choice and not (self.omit.isChecked() or self.playground.currentData()):
                self.error("Choose the original playground, leave out playground files or cancel adoption.")
                (self.playground if self.playground.isVisible() else self.omit).setFocus()
                return
        if self.keep_legacy and not self.consent.isChecked():
            self.error("Choose whether to adopt the existing data first.")
            self.consent.setFocus()
            return
        if self.new.text() != self.confirm.text():
            self.error("The passwords do not match. Enter them again.")
            self.clear_secrets()
            self.new.setFocus()
            return
        if self.protection_requested and not self.new.text() and not self.unprotected.isChecked():
            self.error("You requested password protection.")
            self.new.setFocus()
            return
        if self.action == "Change password" and not self.new.text():
            self.error("Choose a nonempty password. Protection cannot be removed.")
            return
        if self.profile and self.profile.protected and not self.password.text():
            self.error("Enter the current password.")
            return
        if self.action in ("Reset", "Clean up originals") and not self.consent.isChecked():
            self.error("Confirm permanent deletion first.")
            return
        self.shell.submit(self)


class SecurityPanel(Panel):
    def __init__(self, shell: ProfileWindow):
        super().__init__()
        session = shell.session
        self.setWindowTitle("Privacy & security")
        layout = QVBoxLayout(self)
        heading = note("PRIVACY & SECURITY")
        heading.setObjectName("pageHeading")
        layout.addWidget(heading)
        layout.addWidget(note(f"{session.profile.name}  ·  {session.kind.title()}"))
        self.actions: dict[str, QPushButton] = {}
        guest = session.kind == "guest"
        if guest:
            layout.addWidget(note("Guest history exists only in memory. Lock or exit discards the session."))
        elif session.profile.protected:
            layout.addWidget(note("The profile is password protected. " + LOSS))
        else:
            layout.addWidget(note(OPEN))
        self.lock = button("End Guest" if guest else "Lock or switch profile", shell.lock)
        layout.addWidget(self.lock)
        if not guest:
            names = ["Rename", "Change password", "Backup"]
            if session.kind == "testing":
                names.append("Reset")
            if manifest := session.read("legacy_cleanup", "manifest"):
                from lynx_core.legacy_profile import cleanup_supported
                from lynx_core.permission_manager import get_permission_manager

                layout.addWidget(note("Legacy originals may still be readable in plaintext."))
                bindings = get_permission_manager().bindings
                if bindings and bindings.incomplete:
                    layout.addWidget(note("A private collection needs attention. Check its notice in Sources. "
                                          "Keep all originals and the migration backup."))
                elif cleanup_supported(manifest):
                    names.append("Clean up originals")
                else:
                    layout.addWidget(note("This migration lacks complete cleanup proof. "
                                          "Keep the originals and your protected backup."))
            for name in names:
                self.actions[name] = button(name, partial(shell.open_form, name, session.profile))
                layout.addWidget(self.actions[name])
            layout.addWidget(note("Restore from the profile picker. Password changes cannot protect earlier "
                                  "copies. External originals and operating-system storage remain separate."))
        layout.addStretch()


class ProfileWindow(QMainWindow):
    """Public shell. Retire every job, handle and private widget before another login."""

    def __init__(self, view_factory: Callable, store: ProfileStore | None = None):
        super().__init__()
        self.store = store or ProfileStore()
        self.factory = view_factory
        self.setWindowTitle(f"Lynx {__version__}")
        self.setFont(typeface(Appearance(), 15))
        self.setStyleSheet(style_sheet(Appearance()))
        self.setMinimumSize(400, 340)
        self._window_size()
        self.job: StorageJob | None = None
        self._handlers = None
        self.session: ProfileSession | None = None
        self.binding = None
        self.view = None
        self.leaving = False
        self.exiting = False
        self._after = None
        self._ready = False
        self._failed = False
        self._allow_close = False
        container = QWidget()
        outer = QVBoxLayout(container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        chrome = QWidget()
        chrome.setObjectName("chrome")
        row = QHBoxLayout(chrome)
        row.setContentsMargins(12, 4, 9, 4)
        self.status = QLabel("LYNX")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setFont(typeface(Appearance(), 13, display=True))
        self.status.setStyleSheet(f"color: {ACCENT}")
        row.addWidget(self.status, 1)
        self.lock_button = button("Lock", self.lock)
        self.lock_button.hide()
        self.minimize = button("−", self.showMinimized)
        self.toggle = button("", self.toggle_fullscreen)
        self.toggle.setIcon(_window_icon(True))
        self.toggle.setIconSize(QSize(20, 20))
        self.exit = button("×", self.request_exit)
        for control, title in (
            (self.lock_button, "Lock or switch profile"),
            (self.minimize, "Minimize"), (self.toggle, "Restore window"),
            (self.exit, "Exit Lynx"),
        ):
            control.setAccessibleName(title)
            control.setToolTip(title)
            control.setMinimumSize(40, 30)
            row.addWidget(control)
        outer.addWidget(chrome)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.setCentralWidget(container)
        self.picker = ProfilePicker(self)
        self.pages = Pages(self.picker)
        self.stack.addWidget(self.pages)
        self.wait = note("Locking…")
        self.wait.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.wait)
        self.picker.refresh()
        self.interaction = InlineInteraction(self)
        for title, keys, action in (
            ("Toggle fullscreen", ["F11"], self.toggle_fullscreen),
            ("Exit", ["Ctrl+Q", "Alt+F4"], self.request_exit),
            ("Lock profile", ["Ctrl+L"], self.lock),
        ):
            shortcut = QAction(title, self)
            shortcut.setShortcuts(keys)
            shortcut.triggered.connect(action)
            self.addAction(shortcut)
        self.setWindowState(Qt.WindowState.WindowFullScreen)

    def _window_size(self) -> None:
        available = self.screen().availableGeometry()
        self.resize(min(1060, available.width() - 42), min(710, available.height() - 64))
        self.move(available.center() - self.rect().center())

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
            self._window_size()
        else:
            self.showFullScreen()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "toggle"):
            label = "Restore window" if self.isFullScreen() else "Enter fullscreen"
            self.toggle.setAccessibleName(label)
            self.toggle.setToolTip(label + "  ·  F11")
            self.toggle.setIcon(_window_icon(self.isFullScreen()))
            if self.view:
                self.view.footer.bars.refresh()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and not self.busy:
            if self.view:
                self.view.keyPressEvent(event)
            else:
                self.pages.back()
            return
        focus = QApplication.focusWidget()
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return) and isinstance(focus, QPushButton):
            focus.click()
            return
        super().keyPressEvent(event)

    @property
    def busy(self) -> bool:
        return self.leaving or self.job is not None or self._failed

    def _start(self, work: Callable, done: Callable, failed: Callable) -> None:
        if self.busy:
            return
        self.status.setText("WORKING…")
        self.stack.setEnabled(False)
        self.job = StorageJob(self, work)
        self._handlers = (done, failed)
        self.job.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        self.job.start()

    @Slot()
    def _finished(self) -> None:
        job = self.job
        if job is None:
            return
        if not job.wait(0):
            QTimer.singleShot(5, self, self._finished)
            return
        self.job = None
        done, failed = self._handlers
        self._handlers = None
        self.status.setText("LYNX")
        self.stack.setEnabled(True)
        result, job.result = job.result, None
        message = job.message
        job.deleteLater()
        if self.leaving:
            if isinstance(result, ProfileSession):
                result.close()
            self._settle()
        elif message:
            failed(message)
        else:
            done(result)

    def security_panel(self) -> Panel:
        return SecurityPanel(self)

    def open_form(self, action: str, profile: Profile | None = None) -> None:
        if not self.busy:
            pages = self.view.pages if self.view else self.pages
            pages.present(ProfileForm(self, action, profile))

    def unlock(self, profile: Profile, password: str, failed: Callable) -> None:
        self._start(partial(self.store.unlock, profile.identifier, password), self._enter, failed)

    def guest(self) -> None:
        if not self.busy:
            try:
                self._enter(self.store.guest())
            except ProfileError as error:
                self.picker.message(str(error))

    def _enter(self, session: ProfileSession) -> None:
        self.pages.clear_panels()
        self.session = session
        self.binding = session.bound()
        self.binding.__enter__()
        try:
            self.view = self.factory(self)
        except (ProfileError, *DB_ERRORS, OSError, RuntimeError, ValueError):
            self._return_to_picker("Unable to open the profile. Verify local data and settings.")
            return
        self.view.cleaned.connect(self._retired)
        self.stack.addWidget(self.view)
        self.stack.setCurrentWidget(self.view)
        self.lock_button.setText("End Guest" if session.kind == "guest" else "Lock")
        self.lock_button.show()
        self.view.show_home()
        if session.kind == "guest":
            self.status.setText("GUEST  ·  TEMPORARY")

    def submit(self, form: ProfileForm) -> None:
        action = form.action
        name = form.name.text()
        password, new = form.password.text(), form.new.text()
        previous = form.original.text() if form.different.isChecked() else None
        path = Path(form.path.text())
        form.clear_secrets()
        if action == "Unlock":
            self.unlock(form.profile, password, form.error)
            return
        if action in ("Adopt", "Create Profile", "Restore"):
            if action == "Adopt":
                choice = form.playground.currentData()
                work = partial(self.store.adopt, name, new, inventory=form.review,
                               playground=Path(choice) if choice else None,
                               omit_playground=form.omit.isChecked(),
                               allow_missing_notes=form.consent.isChecked())
            elif action == "Restore":
                work = partial(self.store.restore, path, password, name)
            else:
                work = partial(self.store.create, name, new, testing=form.testing.isChecked())
            self._start(work, self._created, form.error)
            return
        session = self.session
        if not session or session.profile != form.profile:
            return
        if action in ("Backup", "Clean up originals"):
            if action == "Backup":
                work = partial(self.store.backup, session, password, path)
            else:
                work = partial(self.store.cleanup_legacy, session, password, confirmed=True,
                               backup_password=previous, project_root=form.project_root())

            def saved(result) -> None:
                form.accept()
                self.view._settings("Privacy & security")
                self.view.pages.current.content.layout().insertWidget(1, note(
                    "Backup saved." if action == "Backup" else "Verified legacy originals removed."
                ))

            self._start(work, saved, form.error)
            return
        identifier = session.profile.identifier
        if action == "Reset":
            work = partial(self.store.reset_testing, identifier, password, confirmed=True)
        elif action == "Change password":
            work = partial(self.store.change_password, identifier, password, new)
        elif action == "Rename":
            work = partial(self.store.rename, identifier, password, name)
        else:
            return

        def authenticated(result) -> None:
            self._after = work
            self.lock()

        self._start(partial(self.store.authenticate, session, password), authenticated, form.error)

    def _created(self, profile: Profile) -> None:
        self.pages.clear_panels()
        self.picker.refresh("Profile ready. Select a name to continue.", profile)

    @Slot()
    def lock(self) -> None:
        if self.view and not self._failed:
            self.stack.setCurrentWidget(self.wait)
            self.wait.setText("Locking…")
            self.lock_button.hide()
            self.status.setText("LYNX")
            self.interaction.clear()
            self.leaving = True
            self.view.shutdown(locking=True)

    @Slot()
    def request_exit(self) -> None:
        self.interaction.clear()
        if self._failed:
            self._quit()
            return
        self.exiting = self.leaving = True
        self._after = None
        if self.view:
            self.view.shutdown(locking=False)
        else:
            self.pages.clear_panels()
            self.stack.setCurrentWidget(self.wait)
            self.wait.setText("Closing…")
        self._settle()

    @Slot(bool)
    def _retired(self, ok: bool) -> None:
        self._ready = True
        self._failed = not ok
        self._settle()

    def _settle(self) -> None:
        if self.job or (self.view and not self._ready):
            return
        if self.view:
            old, self.view = self.view, None
            self.stack.setCurrentWidget(self.wait)
            self.stack.removeWidget(old)
            old.deleteLater()
        self._return_to_picker()

    def _return_to_picker(self, message: str = "") -> None:
        self.lock_button.hide()
        self.status.setText("LYNX")
        if self.binding:
            self.binding.__exit__(None, None, None)
            self.binding = None
        if self.session:
            try:
                self.session.close()
            except (ProfileError, *DB_ERRORS, OSError):
                self._failed = True
            self.session = None
        self._ready = self.leaving = False
        after, self._after = self._after, None
        if self.exiting:
            self._quit()
        elif self._failed:
            self.wait.setText("Session cleanup failed. Exit Lynx before opening another profile.")
            self.stack.setCurrentWidget(self.wait)
        elif after:
            self.wait.setText("Applying profile changes…")
            self._start(after, lambda profile: self._show_picker("Changes applied.", profile),
                        self._show_picker)
        else:
            self._show_picker(message)

    def _show_picker(self, message: str, profile: Profile | None = None) -> None:
        self.stack.setCurrentWidget(self.pages)
        self.picker.refresh(message, profile)

    def _quit(self) -> None:
        self._allow_close = True
        QTimer.singleShot(0, self, self.close)

    def closeEvent(self, event) -> None:
        if self._allow_close:
            event.accept()
        else:
            event.ignore()
            self.request_exit()
