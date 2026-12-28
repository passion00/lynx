"""Qt views for local fact management. Storage and ranking remain UI independent."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from lynx_core.database import LynxDatabase
from lynx_core.memory_text import fold

CATEGORIES = ["general", "identity", "family", "preference", "project", "technical_context"]


class FactEditor(QDialog):
    def __init__(self, row: dict | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        if parent:
            self.setFont(parent.font())
        self.setWindowTitle("Edit memory" if row else "Add memory")
        self.resize(460, 220)
        self.category = QComboBox()
        self.category.setEditable(True)
        self.category.addItems(CATEGORIES)
        self.category.setCurrentText((row or {}).get("category") or "general")
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Enter one lasting fact or preference.")
        self.text.setPlainText((row or {}).get("fact", ""))
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QFormLayout(self)
        layout.addRow("Category", self.category)
        layout.addRow("Memory", self.text)
        layout.addRow(buttons)
        self.text.setFocus()

    def accept(self) -> None:
        if not self.text.toPlainText().strip():
            self.text.setFocus()
            return
        super().accept()


class MemoryManager(QDialog):
    def __init__(self, db: LynxDatabase, parent: QWidget | None = None):
        super().__init__(parent)
        if parent:
            self.setFont(parent.font())
        self.setWindowTitle("Memory Manager")
        self.resize(820, 510)
        if parent:
            self.resize(self.size().boundedTo(parent.size()))
        self.db = db
        self.source_target: tuple[int, int | None] | None = None
        self.rows: list[dict] = []
        self.visible: list[dict] = []
        self.stats = QLabel()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search remembered facts")
        self.search.setClearButtonEnabled(True)
        self.category = QComboBox()
        self.conflicts = QCheckBox("Conflicts only")
        self.conflicts.setToolTip("Review competing values, including superseded facts.")
        filters = QHBoxLayout()
        for widget in (self.search, self.category, self.conflicts):
            filters.addWidget(widget)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Memory", "Category", "State", "Modified"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(110)
        self.add_button = QPushButton("Add…")
        self.edit_button = QPushButton("Edit…")
        self.toggle_button = QPushButton("Disable")
        self.forget_button = QPushButton("Forget…")
        self.source_button = QPushButton("Open source")
        close = QPushButton("Close")
        actions = QHBoxLayout()
        for widget in (
            self.add_button,
            self.edit_button,
            self.toggle_button,
            self.forget_button,
            self.source_button,
        ):
            actions.addWidget(widget)
        actions.addStretch()
        actions.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.stats)
        layout.addLayout(filters)
        layout.addWidget(self.table)
        layout.addWidget(self.detail)
        layout.addLayout(actions)
        self.add_button.clicked.connect(self.add)
        self.edit_button.clicked.connect(self.edit)
        self.toggle_button.clicked.connect(self.toggle)
        self.forget_button.clicked.connect(self.forget)
        self.source_button.clicked.connect(self.open_source)
        close.clicked.connect(self.reject)
        self.search.textChanged.connect(self.filter_rows)
        self.category.currentIndexChanged.connect(self.filter_rows)
        self.conflicts.toggled.connect(self.filter_rows)
        self.table.itemSelectionChanged.connect(self.inspect)
        self.table.cellDoubleClicked.connect(self.edit)
        self.refresh()

    def refresh(self) -> None:
        self.rows = self.db.list_facts()
        total = len(self.rows)
        active = sum(bool(row["is_active"]) for row in self.rows)
        conflicts = len({row["memory_key"] for row in self.rows if row["conflict"]})
        self.stats.setText(
            f"{total} memories   ·   {active} active   ·   {total - active} inactive"
            f"   ·   Conflicts {conflicts}"
        )
        category = self.category.currentData()
        self.category.blockSignals(True)
        self.category.clear()
        self.category.addItem("All categories", "")
        for value in sorted({row["category"] or "general" for row in self.rows}):
            self.category.addItem(value, value)
        self.category.setCurrentIndex(max(0, self.category.findData(category)))
        self.category.blockSignals(False)
        self.filter_rows()

    def selected(self) -> dict | None:
        index = self.table.currentRow()
        return self.visible[index] if 0 <= index < len(self.visible) else None

    def filter_rows(self) -> None:
        previous = (self.selected() or {}).get("id")
        needle = fold(self.search.text().strip())
        category = self.category.currentData()
        self.visible = [
            row
            for row in self.rows
            if (not needle or needle in fold(row["fact"]))
            and (not category or category == (row["category"] or "general"))
            and (not self.conflicts.isChecked() or row["conflict"])
        ]
        if self.conflicts.isChecked():
            self.visible.sort(key=lambda row: row["memory_key"])
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.visible))
        selected = 0
        for index, row in enumerate(self.visible):
            if row["id"] == previous:
                selected = index
            state = (
                "Active"
                if row["is_active"]
                else ("Superseded" if row["superseded_by"] else "Disabled")
            )
            if row["conflict"] and row["is_active"]:
                state = "Current"
            date = (row["updated_at"] or row["created_at"] or "").replace("T", " ")[:16]
            for column, value in enumerate(
                (row["fact"], row["category"] or "general", state, date)
            ):
                self.table.setItem(index, column, QTableWidgetItem(value))
        if self.visible:
            self.table.selectRow(selected)
        self.table.blockSignals(False)
        self.inspect()

    def inspect(self) -> None:
        row = self.selected()
        for button in (self.edit_button, self.toggle_button, self.forget_button):
            button.setEnabled(row is not None)
        self.source_button.setEnabled(bool(row and row["source_conversation_id"]))
        if not row:
            self.detail.setPlainText("No matching memories.")
            return
        self.toggle_button.setText("Disable" if row["is_active"] else "Reactivate")
        chat = row["source_conversation_id"]
        source = (
            f"{row['source_title']} (chat {chat})" if chat else "Manual or source unavailable"
        )
        if row["source_message_id"]:
            source += f", message {row['source_message_id']}"
        key = (row["memory_key"] or "").replace(".", " ").replace("_", " ")
        conflict = f"   ·   Competing values for {key}" if row["conflict"] else ""
        created = (row["created_at"] or "unknown").replace("T", " ")[:19]
        modified = (row["updated_at"] or "unknown").replace("T", " ")[:19]
        self.detail.setPlainText(
            f"#{row['id']}   ·   {source}{conflict}\n"
            f"Created {created}   ·   Modified {modified}"
            f"   ·   Confidence {float(row['confidence'] or 0):.0%}\n{row['fact']}"
        )

    def _change(self, update: Callable) -> None:
        try:
            update()
            self.refresh()
        except (sqlite3.Error, ValueError):
            QMessageBox.warning(self, "Memory Manager", "Could not update this memory.")

    def add(self) -> None:
        self._editor(None)

    def edit(self) -> None:
        if row := self.selected():
            self._editor(row)

    def _editor(self, row: dict | None) -> None:
        dialog = FactEditor(row, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            text = dialog.text.toPlainText()
            category = dialog.category.currentText().strip() or "general"
            if row:
                self._change(lambda: self.db.edit_fact(row["id"], text, category))
            else:
                self.search.clear()
                self.category.setCurrentIndex(0)
                self.conflicts.setChecked(False)
                self._change(lambda: self.db.save_fact(text, category))
        dialog.deleteLater()

    def toggle(self) -> None:
        if row := self.selected():
            self._change(lambda: self.db.set_fact_active(row["id"], not row["is_active"]))

    def forget(self) -> None:
        row = self.selected()
        if (
            row
            and QMessageBox.question(
                self,
                "Forget memory?",
                "Permanently delete this memory and its cached embedding? Lynx will disable "
                "matching duplicate facts and keep other saved facts available. "
                "To prevent paraphrases from bringing it back, Lynx will exclude all existing chat text "
                "and summaries from automatic context, including this chat. You can still read and search them.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        ):
            self._change(lambda: self.db.forget_fact(row["id"]))

    def open_source(self) -> None:
        row = self.selected()
        if row and row["source_conversation_id"]:
            self.source_target = (row["source_conversation_id"], row["source_message_id"])
            self.accept()
