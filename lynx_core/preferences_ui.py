"""Small, session-local settings panes that do not require a model restart."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QVBoxLayout

from lynx_core.panels import Panel, button, note
from lynx_core.profile_storage import DB_ERRORS, FileAccess, ProfileError, active_session
from lynx_core.settings import LynxSettings, save_settings


def information(name: str, text: str) -> Panel:
    panel = Panel()
    layout = QVBoxLayout(panel)
    heading = note(name.upper())
    heading.setObjectName("pageHeading")
    layout.addWidget(heading)
    layout.addWidget(note(text))
    layout.addStretch()
    return panel


class Preferences(Panel):
    def __init__(self, name: str):
        super().__init__()
        self.setWindowTitle(name)
        outer = QVBoxLayout(self)
        heading = note(name.upper())
        heading.setObjectName("pageHeading")
        outer.addWidget(heading)
        self.content = QVBoxLayout()
        self.content.setSpacing(14)
        outer.addLayout(self.content)
        outer.addStretch()
        self.notice = note()
        outer.addWidget(self.notice)
        actions = QHBoxLayout()
        actions.addStretch()
        self.cancel = button("Cancel", self.reject)
        self.apply = button("Apply", self.accept)
        actions.addWidget(self.cancel)
        actions.addWidget(self.apply)
        outer.addLayout(actions)

    def save(self) -> None:
        raise NotImplementedError

    def accept(self) -> None:
        try:
            self.save()
        except (*DB_ERRORS, ProfileError, OSError, ValueError):
            self.notice.setText("Could not save preferences. Check local storage and retry.")
            return
        super().accept()


class General(Preferences):
    def __init__(self, settings: LynxSettings, on_saved: Callable[[LynxSettings], None]):
        super().__init__("General")
        self.settings = settings
        self.on_saved = on_saved
        session = active_session()
        identity = session.profile.name if session else "Local"
        self.content.addWidget(note(f"{identity}  ·  This profile"))
        self.content.addWidget(note(
            "Your speaker label appears on new messages and when reopening a chat. "
            "Lynx keeps its name. Manage the profile itself in Privacy & security."
        ))
        self.label = QLineEdit(settings.user_name)
        self.label.setAccessibleName("Your chat label")
        self.label.setMaxLength(64)
        self.label.setPlaceholderText("You")
        self.content.addWidget(self.label)
        self.content.addWidget(note(
            "F11   Fullscreen     ·     Esc   Back     ·     Ctrl+Q   Exit\n"
            "Ctrl+L   Lock     ·     Ctrl+M   Memory Manager     ·     Ctrl+Shift+S   Sources"
        ))

    def save(self) -> None:
        updated = replace(self.settings, user_name=self.label.text())
        save_settings(updated)
        self.on_saved(updated)


class FilePermissions(Preferences):
    def __init__(self):
        super().__init__("Files & permissions")
        self.session = active_session()
        policy = self.session.file_access if self.session else FileAccess(False, False)
        self.reads = QCheckBox("Allow external file reads in this profile")
        self.reads.setChecked(policy.reads)
        self.writes = QCheckBox("Allow new notes in the private playground")
        self.writes.setChecked(policy.writes)
        self.content.addWidget(self.reads)
        self.content.addWidget(note(
            "This includes file tools, attachments, wallpaper selection and Sources. "
            "System paths, credentials and private Lynx storage stay restricted. "
            "Remove saved indexes under Sources. External originals remain outside profile protection."
        ))
        self.content.addWidget(self.writes)
        self.content.addWidget(note(
            "Existing notes remain readable. Lynx refuses overwrites and arbitrary filesystem writes. "
            "Each new operation checks this policy. Stop any active generation or indexing separately."
        ))
        commands = note(
            "read file: /path/to/file     ·     inspect file: /path/to/file\n"
            "list directory: /path/to/folder     ·     ls: /path/to/folder\n"
            "search files: pattern in /path/to/root\n"
            "search text: query in /path/to/root\n"
            "write playground: note.txt <<< content\n"
            "read file: playground/note.txt"
        )
        self.content.addWidget(commands)
        self.apply.setEnabled(self.session is not None)

    def save(self) -> None:
        self.session.set_file_access(FileAccess(self.reads.isChecked(), self.writes.isChecked()))
