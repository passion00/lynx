"""Cold Signal collection controls and read-only, application-issued references."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
from enum import StrEnum
from html import escape
from pathlib import Path

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal, Slot
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QDialogButtonBox, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from lynx_core.panels import Panel, PathPicker, Prompt, present
from lynx_core.profile_storage import DB_ERRORS, active_session, session_worker
from lynx_core.document_store import Collection, DocumentStore
from lynx_core.model_http import Cancellation, Cancelled
from lynx_core.turn_types import Tool, TurnFailure, TurnReport, Verification


class SourceAction(StrEnum):
    LIST = "list"
    ADD = "add"
    REFRESH = "refresh"
    RENAME = "rename"
    CLEAR = "clear"
    DISABLE = "disable"
    ENABLE = "enable"
    REMOVE = "remove"
    OPEN = "open"


@dataclass(frozen=True)
class SourceJob:
    action: SourceAction
    collection: str = ""
    name: str = field(default="", repr=False)
    path: Path | None = field(default=None, repr=False)
    report: TurnReport | None = field(default=None, repr=False)
    handle: str = ""


@dataclass(frozen=True)
class Library:
    collections: list[Collection]
    added: str = ""


@dataclass(frozen=True)
class Excerpt:
    handle: str
    text: str = field(repr=False)


class SourceWorker(QObject):
    """The GUI owns this worker until its native thread has joined."""

    finished = Signal(object)
    error = Signal(str)
    progress = Signal(object, int)

    def __init__(self, job: SourceJob):
        super().__init__()
        self.session = active_session()
        self.job = job
        self.cancel = Cancellation()
        self.output: Library | Excerpt | None = None
        self.message = ""

    def _execute(self, store: DocumentStore) -> Library | Excerpt:
        self.cancel.check()
        job = self.job
        action, collection = job.action, job.collection
        added = ""
        if action == SourceAction.OPEN:
            return Excerpt(job.handle, store.open_citation(job.report, job.handle, self.cancel))
        if action == SourceAction.ADD:
            added = collection = store.add(job.name, job.path)
        if action in (SourceAction.ADD, SourceAction.REFRESH):
            store.refresh(collection, self.cancel, lambda count: self.progress.emit(self.cancel, count))
        elif action == SourceAction.RENAME:
            store.rename(collection, job.name)
        elif action == SourceAction.CLEAR:
            store.clear(collection)
        elif action == SourceAction.REMOVE:
            store.remove(collection)
        elif action in (SourceAction.ENABLE, SourceAction.DISABLE):
            store.enable(collection, action == SourceAction.ENABLE)
        return Library(store.collections(), added)

    @Slot()
    @session_worker
    def run(self) -> None:
        """Compute a plain result off-thread. Delivery waits for native thread teardown."""
        try:
            job = self.job
            citation = job.report.lookup(job.handle) if job.action == SourceAction.OPEN and job.report else None
            if job.action == SourceAction.OPEN and not citation:
                self.message = "This source link has expired. Ask again to refresh it."
                return
            with closing(DocumentStore(temporary=bool(citation and citation.attachment))) as store:
                output = self._execute(store)
            self.cancel.check()
            self.output = output
        except Cancelled:
            self.message = "Indexing stopped. Refresh to finish any remaining documents."
        except TurnFailure as error:
            self.message = str(error)
        except (OSError, *DB_ERRORS, ValueError):
            self.message = "Sources unavailable. Check access to the local index."
        except Exception:
            self.message = "Source operation failed. Try refreshing the collection."

    def deliver(self) -> None:
        if self.cancel.event.is_set():
            self.error.emit("Indexing stopped. Refresh to finish any remaining documents.")
        elif self.output is None:
            self.error.emit(self.message or "Source operation failed. Try refreshing the collection.")
        else:
            result, self.output = self.output, None
            self.finished.emit(result)

    def release(self) -> None:
        """Drop private payloads even if Qt has not processed DeferredDelete yet."""
        self.output = self.job = self.session = None
        self.message = ""


def _note(text: str) -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setText(text)
    return label


def _close(dialog: Panel) -> QDialogButtonBox:
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    return buttons


def _button(title: str, callback) -> QPushButton:
    button = QPushButton(title)
    button.setAccessibleName(title.rstrip("…"))
    button.setAutoDefault(False)
    button.clicked.connect(callback)
    return button


def status(collection: Collection) -> str:
    if not collection.enabled:
        return "Disabled"
    if not collection.refreshed:
        return "Refresh needed"
    when = collection.refreshed[:16].replace("T", " ")
    files = "1 file" if collection.count == 1 else f"{collection.count} files"
    issues = "1 notice" if len(collection.issues) == 1 else f"{len(collection.issues)} notices"
    return f"{files} · {issues} · {when} UTC"


class SourcesDialog(Panel):
    persistent = True
    requested = Signal(object)
    selected = Signal(object)
    stop_requested = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("Sources")
        self.resize(640, 410)
        self.active: Collection | None = None
        self.busy = False
        self._retired = False
        self.select_added = False
        self.pending: SourceJob | None = None
        self.items = QListWidget()
        self.initial_focus = self.items
        self.items.setAccessibleName("Named document collections")
        self.items.currentRowChanged.connect(self._selection)
        self.items.itemActivated.connect(self._use)
        self.notice = _note("Choose a collection to see its index status.")
        self.issues = QPlainTextEdit()
        self.issues.setReadOnly(True)
        self.issues.setAccessibleName("Index status and skipped files")
        self.issues.setTabChangesFocus(True)
        self.issues.setMaximumHeight(87)
        self.add_file = _button("Add file…", lambda: self._add(False))
        self.add_folder = _button("Add folder…", lambda: self._add(True))
        self.refresh = _button("Refresh", lambda: self._change(SourceAction.REFRESH))
        self.rename = _button("Rename…", self._rename)
        self.disable = _button("Disable", self._toggle)
        self.clear = _button("Clear text", lambda: self._change(SourceAction.CLEAR))
        self.remove = _button("Remove", self._remove)
        self.stop = _button("Stop indexing", lambda: self.stop_requested.emit())
        self.stop.hide()
        self.use = _button("Use selection", self._use)
        self.none = _button("Use none", self._none)
        layout = QVBoxLayout(self)
        layout.addWidget(_note(
            "Only selected files and folders are indexed in this profile. "
            "Removing a collection deletes its index. Quotes in chat history remain searchable."
        ))
        top = QHBoxLayout()
        for button in (self.add_folder, self.add_file, self.stop):
            top.addWidget(button)
        top.addStretch()
        layout.addLayout(top)
        layout.addWidget(self.items, 1)
        edit = QHBoxLayout()
        for button in (self.refresh, self.rename, self.disable, self.clear, self.remove):
            edit.addWidget(button)
        layout.addLayout(edit)
        layout.addWidget(self.notice)
        layout.addWidget(self.issues)
        bottom = QHBoxLayout()
        bottom.addWidget(self.none)
        bottom.addWidget(self.use)
        bottom.addStretch()
        bottom.addWidget(_close(self))
        layout.addLayout(bottom)
        self._selection()

    def current(self) -> Collection | None:
        item = self.items.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _selection(self) -> None:
        if self._retired:
            return
        current = self.current()
        for button in (self.add_folder, self.add_file):
            button.setEnabled(not self.busy)
        for button in (self.rename, self.disable, self.clear):
            button.setEnabled(bool(current and not self.busy))
        self.remove.setEnabled(bool(current and not self.pending))
        for button in (self.use, self.refresh):
            button.setEnabled(bool(current and current.enabled and not self.busy))
        enabled = current and not current.enabled
        self.disable.setText("Enable" if enabled else "Disable")
        self.disable.setAccessibleName(self.disable.text())
        self.issues.setPlainText("\n".join(current.issues) if current else "")
        if not self.busy:
            self.notice.setText(status(current) if current else "Add a TXT, MD, PDF, DOCX or folder.")

    def _use(self) -> None:
        if self.current() and self.use.isEnabled():
            self.active = self.current()
            self.selected.emit(self.active)
            self.reject()

    def _none(self) -> None:
        self.select_added = False
        self.active = None
        self.selected.emit(None)
        self.reject()

    def _add(self, folder: bool) -> None:
        picker = PathPicker("Select project folder" if folder else "Select document", folder=folder)

        def choose() -> None:
            path = Path(picker.paths[0])
            prompt = Prompt("New collection", "Name", "Add", path.name[:80])
            present(self, prompt, lambda: self.submit(
                SourceJob(SourceAction.ADD, name=prompt.entry.text(), path=path)
            ))

        present(self, picker, choose)

    def _change(self, action: SourceAction, name: str = "") -> None:
        if current := self.current():
            self.submit(SourceJob(action, current.id, name))

    def _toggle(self) -> None:
        if current := self.current():
            self._change(SourceAction.DISABLE if current.enabled else SourceAction.ENABLE)

    def _remove(self) -> None:
        if current := self.current():
            prompt = Prompt("Remove collection?", "Delete the local index for this collection? "
                            "Original documents and chat history will remain.", "Remove")
            present(self, prompt, lambda: self.submit(SourceJob(SourceAction.REMOVE, current.id)))

    def _rename(self) -> None:
        if current := self.current():
            prompt = Prompt("Rename collection", "Name", "Rename", current.name)
            present(self, prompt, lambda: self.submit(
                SourceJob(SourceAction.RENAME, current.id, prompt.entry.text())
            ))

    def submit(self, job: SourceJob) -> None:
        if self._retired:
            return
        if self.busy:
            if job.action == SourceAction.REMOVE:
                self.pending = job
                self.stop_requested.emit()
                self._selection()
            return
        self.busy = True
        self.select_added = job.action == SourceAction.ADD
        indexing = job.action in (SourceAction.REFRESH, SourceAction.ADD)
        self.stop.setVisible(indexing)
        self.notice.setText("Indexing…" if indexing else "Updating sources…")
        self._selection()
        self.requested.emit(job)

    @Slot(int)
    def progress(self, count: int) -> None:
        if self.busy and not self._retired:
            self.notice.setText(f"Indexing · {count} files ready")

    def retire(self) -> None:
        self._retired = True
        self.active = self.pending = None
        self.busy = self.select_added = False
        self.setEnabled(False)
        with QSignalBlocker(self.items):
            self.items.clear()
        self.issues.clear()
        self.notice.clear()

    @Slot(object)
    def updated(self, library: Library) -> None:
        if self._retired:
            return
        self.busy = False
        self.stop.hide()
        previous = self.current()
        active = (library.added if self.select_added else "") or (self.active.id if self.active else "")
        self.select_added = False
        select = library.added or (previous.id if previous else active)
        self.active = None
        # A LIST on reopen usually changes nothing. Retain the view's items
        # and selection instead of resetting the model during a pending layout.
        with QSignalBlocker(self.items):
            while self.items.count() > len(library.collections):
                self.items.takeItem(self.items.count() - 1)
            selected_row = 0
            for index, item in enumerate(library.collections):
                using = item.id == active and item.enabled
                if using:
                    self.active = item
                marker = "● " if using else ""
                text = f"{marker}{item.name}   ·   {status(item)}"
                row = self.items.item(index)
                if row is None:
                    row = QListWidgetItem(self.items)
                if row.text() != text or row.data(Qt.ItemDataRole.UserRole) != item:
                    row.setText(text)
                    row.setData(Qt.ItemDataRole.UserRole, item)
                    row.setToolTip(status(item))
                if item.id == select:
                    selected_row = index
            self.items.setCurrentRow(selected_row)
        self._selection()
        self.selected.emit(self.active)
        self._next()

    def _next(self) -> None:
        if self.pending:
            job, self.pending = self.pending, None
            self.submit(job)

    @Slot(str)
    def failed(self, message: str) -> None:
        if self._retired:
            return
        self.busy = False
        self.stop.hide()
        self._selection()
        self.notice.setText(message)
        self._next()


class DetailsDialog(Panel):
    open_source = Signal(str)

    def __init__(self, report: TurnReport, parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("Answer details")
        self.resize(550, 380)
        layout = QVBoxLayout(self)
        layout.addWidget(_note(report.decision.explanation + " " + report.template_status))
        detail = QPlainTextEdit()
        detail.setAccessibleName("Operations and checks")
        detail.setReadOnly(True)
        detail.setTabChangesFocus(True)
        lines = [f"Answer  ·  {report.answer_verification.title()}"]
        if report.indexed_records:
            lines.extend((f"Evidence  ·  {report.evidence_verification.title()}",
                          f"Arithmetic  ·  {report.arithmetic_verification.title()}"))
        for step, result in enumerate(report.results, 1):
            state = (result.failure or result.verification).title()
            if result.success and result.verification == Verification.UNCHECKED:
                if result.tool == Tool.SEARCH:
                    state = "Complete"
                elif step < len(report.results) and report.results[step].tool == Tool.VERIFY:
                    state = "Evaluated"
            label = "Read · Source revision" if result.tool == Tool.READ else result.tool.title()
            if result.success and not result.covers_question:
                label = "Arithmetic only"
            lines.append(f"{step}   {label}  ·  {state}\n{result.detail}")
            if result.inputs:
                if report.citations:
                    lines.append("Selected records\n" + "\n".join(result.inputs))
                else:
                    lines.append("Inputs  ·  " + ", ".join(result.inputs))
            if result.operations:
                lines.append("Steps  ·  " + " → ".join(result.operations))
        detail.setPlainText("\n\n".join(lines) if lines else "No tool actions.")
        layout.addWidget(detail, 1)
        for citation in report.citations:
            button = _button("", lambda checked=False, key=citation.handle: self.open_source.emit(key))
            button.setText(button.fontMetrics().elidedText(citation.label, Qt.TextElideMode.ElideMiddle, 440)
                           .replace("&", "&&"))
            button.setAccessibleName("Open " + citation.label)
            layout.addWidget(button)
        layout.addWidget(_close(self))


class ExcerptDialog(Panel):
    def __init__(self, label: str, text: str, parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("Source excerpt")
        self.resize(560, 330)
        layout = QVBoxLayout(self)
        title = _note(self.fontMetrics().elidedText(label, Qt.TextElideMode.ElideMiddle, 510))
        title.setAccessibleName(label)
        title.setToolTip(f"<qt>{escape(label)}</qt>")
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(title)
        excerpt = QPlainTextEdit()
        excerpt.setAccessibleName("Read-only source passage")
        excerpt.setReadOnly(True)
        excerpt.setTabChangesFocus(True)
        excerpt.setPlainText(text)
        cursor = excerpt.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.movePosition(QTextCursor.MoveOperation.Start, QTextCursor.MoveMode.KeepAnchor)
        excerpt.setTextCursor(cursor)
        layout.addWidget(excerpt)
        layout.addWidget(_close(self))
        excerpt.setFocus()
