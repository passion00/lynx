"""Lynx desktop application. Keep slow work off the Qt event thread."""

import html
import logging
import sys
from contextlib import ExitStack, closing
from dataclasses import replace
from functools import partial
from pathlib import Path

# Apply the process-wide runtime opt-out before loading native dependencies.
from lynx_core import __version__

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QImage, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from lynx_core.active_memory import ActiveMemory
from lynx_core.appearance import Appearance
from lynx_core.appearance_dialog import AppearanceDialog
from lynx_core.cold_signal import Artwork, typeface
from lynx_core.context_budget import (
    conservative_tokens,
    response_reserve,
)
from lynx_core.context_budget import (
    build_messages_for_model as build_messages_for_model,
)
from lynx_core.conversation_search import Match, find_span
from lynx_core.conversation_summarizer import summarize_and_store_current_conversation
from lynx_core.conversation_titles import (
    fallback_conversation_title,
    generate_semantic_title,
)
from lynx_core.database import LynxDatabase
from lynx_core.desktop import Desktop, ModeSelector, style_sheet
from lynx_core.diagnostics import Diagnostics
from lynx_core.fact_extractor import extract_and_store_facts
from lynx_core.file_tool_router import run_autonomous_file_tool
from lynx_core.file_tools import load_attachment_context
from lynx_core.inference import InferenceScheduler, may_contain_facts, trivial_message
from lynx_core.memory_dialog import MemoryManager
from lynx_core.memory_retriever import retrieve_relevant_context
from lynx_core.model_http import Cancellation, Cancelled, inference_scope
from lynx_core.model_response import DeltaBuffer, ModelResponse, stream_chat_completion
from lynx_core.model_server import (
    start_llama_server,
    stop_llama_server,
)
from lynx_core.panels import Choice, Pages, Panel, PathPicker, Prompt, SettingsPage, button, note, present
from lynx_core.profile_storage import DB_ERRORS, ProfileError, active_session, protect_process, session_worker
from lynx_core.preferences_ui import FilePermissions, General, information
from lynx_core.profile_ui import ProfileWindow
from lynx_core.reasoning import TemplateOptions
from lynx_core.semantic_memory import validate_endpoint
from lynx_core.settings import (
    LynxSettings,
    load_settings,
    save_settings,
    server_restart_required,
    validate_host,
)
from lynx_core.text_normalization import normalize_display_text
from lynx_core.text_to_speech import TextToSpeechService, find_installed_voice_models
from lynx_core.source_dialog import (
    DetailsDialog,
    Excerpt,
    ExcerptDialog,
    SourceAction,
    SourceJob,
    SourcesDialog,
    SourceWorker,
    status as collection_status,
)
from lynx_core.turn import SYSTEM_PROMPT, ForegroundTurn, TurnHooks, TurnServices
from lynx_core.turn_types import ExerciseChoice, FailureKind, TurnFailure, TurnReport, TurnRequest
from lynx_core.wikipedia_tool import extract_wikipedia_query

ATTACHMENT_MAX_FILES = 10
ACTIVE_MEMORY_MAX_MESSAGES = 30
SUMMARY_DEADLINE_MS = 30_000


def build_active_memory_from_history(messages: list[dict]) -> ActiveMemory:
    """Build bounded model context from one persisted conversation only."""

    memory = ActiveMemory(
        system_prompt=SYSTEM_PROMPT,
        max_messages=ACTIVE_MEMORY_MAX_MESSAGES,
    )
    for message in messages:
        role = message.get("role")
        content = message.get("content", "")
        if role == "user":
            memory.add_user_message(content)
        elif role == "assistant":
            memory.add_assistant_message(content)
    return memory


def ask_model(
    messages: list[dict[str, str]],
    *,
    on_reasoning_delta=None,
    on_content_delta=None,
    settings: LynxSettings | None = None,
    template: TemplateOptions | None = None,
) -> ModelResponse:
    """
    Send messages to the local llama.cpp server and return Lynx's answer.
    """

    return stream_chat_completion(
        messages,
        settings or load_settings(),
        on_reasoning_delta=on_reasoning_delta,
        on_content_delta=on_content_delta,
        template=template,
    )


def search_label(hit: Match, query: str, viewport: QWidget) -> QLabel:
    """Show an escaped preview centered on the matched text."""
    text = hit.content
    start, end = find_span(text, query) or (0, 0)
    label = QLabel(viewport)
    metrics = label.fontMetrics()
    left = max(0, start - 6)
    before = ("…" if left else "") + text[left:start]
    width = max(100, viewport.width() - 32)
    highlight = metrics.elidedText(text[start:end], Qt.TextElideMode.ElideRight, width)
    if metrics.horizontalAdvance(before + highlight) > width:
        before = ""
    space = width - metrics.horizontalAdvance(before + highlight)
    after = metrics.elidedText(text[end : end + 80], Qt.TextElideMode.ElideRight, max(0, space))
    snippet = (
        html.escape(before)
        + '<span style="background-color:#f4d477;color:#191919">'
        + html.escape(highlight)
        + "</span>"
        + html.escape(after)
    )
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    label.setMargin(4)
    if hit.message_id is None:
        label.setText(f"<b>{snippet}</b><br>Conversation title")
    else:
        title = metrics.elidedText(hit.title, Qt.TextElideMode.ElideRight, int(width * 0.9))
        label.setText(f"<b>{html.escape(title)}</b><br>{snippet}")
    label.setFixedHeight(label.fontMetrics().lineSpacing() * 2 + 12)
    return label


class ModelSettingsDialog(Panel):
    """One settings pane with validation shared by all model and service options."""

    categories = ("Model & reasoning", "Voice", "Memory", "Server")

    def __init__(self, settings: LynxSettings, parent=None, *, category: str | None = None):
        super().__init__(parent)
        self._original = settings
        self.category = category
        if parent:
            self.setFont(parent.font())

        self.setWindowTitle("Lynx Model Settings")
        self.save = None

        self.model_name_input = QLineEdit(settings.model_name)

        self.context_size_input = QSpinBox()
        self.context_size_input.setRange(512, 131072)
        self.context_size_input.setSingleStep(512)
        self.context_size_input.setValue(settings.context_size)

        self.gpu_layers_input = QSpinBox()
        self.gpu_layers_input.setRange(0, 999)
        self.gpu_layers_input.setValue(settings.gpu_layers)

        self.temperature_input = QDoubleSpinBox()
        self.temperature_input.setRange(0.0, 2.0)
        self.temperature_input.setDecimals(2)
        self.temperature_input.setSingleStep(0.05)
        self.temperature_input.setValue(settings.temperature)

        self.max_response_tokens_input = QSpinBox()
        self.max_response_tokens_input.setRange(0, 32768)
        self.max_response_tokens_input.setSingleStep(128)
        self.max_response_tokens_input.setValue(settings.max_response_tokens)
        self.max_response_tokens_input.setSpecialValueText("Automatic")
        self.max_response_tokens_input.setToolTip(
            "Automatic reserves a quarter of the window, up to 2,048 tokens. "
            "Generation may use all space left after the prompt."
        )

        self.mode_input = ModeSelector()
        self.mode_input.setAccessibleName("Default reasoning mode")
        self.mode_input.select_mode(settings.reasoning_mode)
        self.mode_input.setToolTip("Deep adds checks and can take longer. It cannot guarantee correctness.")

        self.fact_extractor_tokens_input = QSpinBox()
        self.fact_extractor_tokens_input.setRange(32, 2048)
        self.fact_extractor_tokens_input.setSingleStep(32)
        self.fact_extractor_tokens_input.setValue(settings.fact_extractor_max_tokens)

        self.tts_voice_model_input = Choice()
        self.tts_voice_model_input.setAccessibleName("Piper voice model")
        self.tts_voice_model_input.setEditable(True)
        self.tts_voice_model_input.setSizeAdjustPolicy(
            Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.tts_voice_model_input.setMinimumContentsLength(18)
        self.tts_voice_model_input.addItems(
            find_installed_voice_models(settings.tts_voice_model)
        )
        self.tts_voice_model_input.setCurrentText(settings.tts_voice_model)

        self.tts_volume_input = QDoubleSpinBox()
        self.tts_volume_input.setRange(0.0, 2.0)
        self.tts_volume_input.setDecimals(2)
        self.tts_volume_input.setSingleStep(0.1)
        self.tts_volume_input.setValue(settings.tts_volume)

        self.tts_length_scale_input = QDoubleSpinBox()
        self.tts_length_scale_input.setRange(0.5, 2.0)
        self.tts_length_scale_input.setDecimals(2)
        self.tts_length_scale_input.setSingleStep(0.1)
        self.tts_length_scale_input.setValue(settings.tts_length_scale)

        self.tts_max_speech_chars_input = QSpinBox()
        self.tts_max_speech_chars_input.setRange(200, 20_000)
        self.tts_max_speech_chars_input.setSingleStep(200)
        self.tts_max_speech_chars_input.setValue(settings.tts_max_speech_chars)
        self.speech = QCheckBox("Read completed answers aloud")
        self.speech.setChecked(settings.tts_enabled)

        self.host_input = QLineEdit(settings.host)

        def timeout_box(value: int, low: int = 5, high: int = 600) -> QSpinBox:
            box = QSpinBox()
            box.setRange(low, high)
            box.setValue(value)
            box.setSuffix(" s")
            return box

        self.request_timeout_input = timeout_box(settings.request_timeout)
        self.startup_timeout_input = timeout_box(settings.startup_timeout)
        self.network_timeout_input = timeout_box(settings.network_timeout, 1, 60)

        self.port_input = QSpinBox()
        self.port_input.setRange(1, 65535)
        self.port_input.setValue(settings.port)

        self.memory_top_k_input = QSpinBox()
        self.memory_top_k_input.setRange(0, 20)
        self.memory_top_k_input.setSpecialValueText("Off")
        self.memory_top_k_input.setValue(settings.memory_top_k)
        self.semantic_input = QCheckBox("Use local embeddings")
        self.semantic_input.setChecked(settings.semantic_enabled)
        self.embedding_endpoint_input = QLineEdit(settings.embedding_endpoint)
        self.embedding_model_input = QLineEdit(settings.embedding_model)
        self.tabs = QStackedWidget()

        def tab(name: str) -> QFormLayout:
            page = QWidget()
            page.setAccessibleName(name)
            self.tabs.addWidget(page)
            form = QFormLayout(page)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            return form

        form_layout = tab("Model")
        voice_layout = tab("Voice")
        memory_layout = tab("Memory")
        memory_layout.addRow("Maximum recalled items", self.memory_top_k_input)
        memory_layout.addRow(self.semantic_input)
        memory_layout.addRow("Loopback endpoint", self.embedding_endpoint_input)
        memory_layout.addRow("Embedding model", self.embedding_model_input)
        description = QLabel(
            "Optional. Sends queries and active facts to a local embedding service you run. "
            "Lynx stores vectors locally and uses keyword matching if it is unavailable."
        )
        description.setWordWrap(True)
        memory_layout.addRow(description)
        self.semantic_input.toggled.connect(self.embedding_endpoint_input.setEnabled)
        self.semantic_input.toggled.connect(self.embedding_model_input.setEnabled)
        self.embedding_endpoint_input.setEnabled(settings.semantic_enabled)
        self.embedding_model_input.setEnabled(settings.semantic_enabled)

        model_files = QHBoxLayout()
        self.model_name_input.setAccessibleName("Cached model or GGUF path")
        model_files.addWidget(self.model_name_input, 1)
        self.model_browse = button("Browse…", lambda: self._browse("models"))
        self.model_browse.setAccessibleName("Browse for a local GGUF")
        model_files.addWidget(self.model_browse)
        form_layout.addRow("Cached model or GGUF path", model_files)
        form_layout.addRow("Context size (-c):", self.context_size_input)
        form_layout.addRow("GPU layers (-ngl):", self.gpu_layers_input)
        form_layout.addRow("Default reasoning", self.mode_input)
        form_layout.addRow("Temperature:", self.temperature_input)
        form_layout.addRow("Max response tokens:", self.max_response_tokens_input)
        form_layout.addRow("Fact extractor tokens:", self.fact_extractor_tokens_input)
        voice_layout.addRow(self.speech)
        voices = QHBoxLayout()
        voices.addWidget(self.tts_voice_model_input, 1)
        self.voice_browse = button("Browse…", lambda: self._browse("voices"))
        self.voice_browse.setAccessibleName("Browse for a Piper voice")
        voices.addWidget(self.voice_browse)
        voice_layout.addRow("Piper voice model", voices)
        voice_layout.addRow("Voice volume:", self.tts_volume_input)
        voice_layout.addRow("Voice length scale:", self.tts_length_scale_input)
        voice_layout.addRow("Max speech characters:", self.tts_max_speech_chars_input)
        server = tab("Server")
        server.addRow("Loopback host", self.host_input)
        server.addRow("Port", self.port_input)
        server.addRow("Startup timeout", self.startup_timeout_input)
        server.addRow("Model inactivity timeout", self.request_timeout_input)
        server.addRow("Wikipedia timeout", self.network_timeout_input)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        self.heading = note()
        self.heading.setObjectName("pageHeading")
        if category:
            self.heading.setText(category.upper())
            self.tabs.setCurrentIndex(self.categories.index(category))
        layout.addWidget(self.heading)
        layout.addWidget(self.tabs)
        self.notice = note()
        layout.addWidget(self.notice)
        layout.addWidget(self.buttons)
        self.setLayout(layout)

    def _browse(self, asset: str) -> None:
        model = asset == "models"
        picker = PathPicker("Choose a local GGUF" if model else "Choose a Piper voice", asset=asset)
        selected = self.model_name_input.setText if model else self.tts_voice_model_input.setCurrentText
        present(self, picker, lambda: selected(picker.paths[0]))

    def accept(self) -> None:
        if self.category in (None, "Server"):
            try:
                validate_host(self.host_input.text().strip())
            except ValueError:
                self.notice.setText("Set the loopback host to 127.0.0.1 or ::1.")
                return
        if (self.category in (None, "Model & reasoning")
                and self.max_response_tokens_input.value() >= self.context_size_input.value()):
            self.notice.setText("Leave some context space for the prompt.")
            return
        if self.category in (None, "Memory") and self.semantic_input.isChecked():
            try:
                validate_endpoint(self.embedding_endpoint_input.text().strip())
            except ValueError:
                self.notice.setText("Use a loopback URL with a port.")
                return
        if self.save is None or self.save(self):
            super().accept()

    def get_settings(self) -> LynxSettings:
        def exact(box: QDoubleSpinBox, original: float) -> float:
            # A hand-edited value can have more precision than the spin box.
            if box.textFromValue(original) == box.textFromValue(box.value()):
                return original
            return box.value()

        settings = replace(
            self._original,
            model_name=self.model_name_input.text().strip(),
            reasoning_mode=self.mode_input.currentData(),
            context_size=self.context_size_input.value(),
            gpu_layers=self.gpu_layers_input.value(),
            temperature=exact(self.temperature_input, self._original.temperature),
            max_response_tokens=self.max_response_tokens_input.value(),
            fact_extractor_max_tokens=self.fact_extractor_tokens_input.value(),
            memory_top_k=self.memory_top_k_input.value(),
            semantic_enabled=self.semantic_input.isChecked(),
            embedding_endpoint=self.embedding_endpoint_input.text().strip(),
            embedding_model=self.embedding_model_input.text().strip(),
            tts_enabled=self.speech.isChecked(),
            tts_voice_model=self.tts_voice_model_input.currentText().strip(),
            tts_volume=exact(self.tts_volume_input, self._original.tts_volume),
            tts_length_scale=exact(self.tts_length_scale_input, self._original.tts_length_scale),
            tts_max_speech_chars=self.tts_max_speech_chars_input.value(),
            host=self.host_input.text().strip(),
            port=self.port_input.value(),
            request_timeout=self.request_timeout_input.value(),
            startup_timeout=self.startup_timeout_input.value(),
            network_timeout=self.network_timeout_input.value(),
        )
        settings.normalize()
        return settings


class WorkerThread(QThread):
    """Notify the GUI only once Qt and native thread cleanup are complete."""

    joined = Signal(object)

    def __init__(self, parent: QObject):
        super().__init__(parent)
        # This QThread object lives on the GUI thread. Keep the identity here
        # so the GUI never queries sender() during concurrent Qt destruction.
        self.finished.connect(self._check_exit, Qt.ConnectionType.QueuedConnection)

    @Slot()
    def _check_exit(self) -> None:
        # finished() precedes deferred deletes and thread-local finalizers.
        # They may need the event loop, so never block it with a joining wait.
        if not self.wait(0):
            QTimer.singleShot(5, self, self._check_exit)
            return
        self.joined.emit(self)
        self.deleteLater()


class SourceThread(WorkerThread):
    """Single blocking job. No worker event loop or queued quit racing the next submission."""

    def __init__(self, parent: QObject, worker: SourceWorker):
        super().__init__(parent)
        self.worker = worker
        worker.setParent(self)

    def run(self) -> None:
        self.worker.run()


class StartServerWorker(QObject):
    finished = Signal()
    error = Signal(str)

    def __init__(self, scheduler: InferenceScheduler, *, restart: bool = False):
        super().__init__()
        self.session = active_session()
        self.scheduler = scheduler
        self.restart = restart
        self.cancel = Cancellation()

    @Slot()
    @session_worker
    def run(self) -> None:
        try:
            with self.scheduler.foreground(self.cancel):
                if self.restart:
                    stop_llama_server()
                start_llama_server()
            self.finished.emit()
        except Exception as error:
            self.error.emit(
                f"Model startup failed ({type(error).__name__}). Check Settings and retry."
            )


class TtsEventBridge(QObject):
    """Deliver background notifications safely to the Qt GUI thread."""

    error = Signal(str)
    memory_changed = Signal(int)


class SendMessageWorker(QObject):
    """One foreground turn. Title and extraction work starts after the GUI saves it."""

    finished = Signal(str, int, object, str)
    error = Signal(object)
    phase_changed = Signal(str)
    attachment_notice = Signal(str, bool)
    reasoning_update = Signal(str)
    content_update = Signal(str)
    context_update = Signal(int, int, int, bool, int)

    def __init__(
        self,
        user_message: str,
        active_messages: list[dict[str, str]],
        conversation_id: int,
        current_message_id: int | None,
        attachment_paths: list[str] | None = None,
        should_generate_title: bool = False,
        scheduler: InferenceScheduler | None = None,
        diagnostics: Diagnostics | None = None,
        settings: LynxSettings | None = None,
        collection_id: str | None = None,
        search_attachments: bool = False,
        choice: ExerciseChoice | None = None,
    ):
        super().__init__()
        self.user_message = user_message
        self.active_messages = active_messages
        self.conversation_id = conversation_id
        self.current_message_id = current_message_id
        self.attachment_paths = list(attachment_paths or [])
        self.should_generate_title = should_generate_title
        self.session = active_session()
        self.scheduler = scheduler
        self.settings = replace(settings or load_settings())
        self.diagnostics = diagnostics or Diagnostics()
        self.cancel = Cancellation(
            self.diagnostics.foreground_request,
            recover=partial(start_llama_server, self.settings) if scheduler else None,
        )

        self.request = TurnRequest(
            user_message, self.settings, conversation_id, current_message_id, self.cancel,
            tuple(self.attachment_paths), collection_id, search_attachments, choice=choice,
        )

    @Slot()
    @session_worker
    def run(self) -> None:
        try:
            gate = (
                self.scheduler.foreground(self.cancel)
                if self.scheduler
                else inference_scope(self.cancel)
            )
            reasoning = DeltaBuffer(self.reasoning_update.emit)
            content = DeltaBuffer(self.content_update.emit)
            hooks = TurnHooks(
                phase=self.phase_changed.emit, context=self.context_update.emit,
                notice=self.attachment_notice.emit, content=content.add, reasoning=reasoning.add,
            )
            services = TurnServices(
                generate=ask_model, recall=retrieve_relevant_context, attachments=load_attachment_context,
                file_router=run_autonomous_file_tool, wiki_query=extract_wikipedia_query,
            )
            with gate, closing(LynxDatabase(self.scheduler.db_path if self.scheduler else None)) as db:
                output = ForegroundTurn(
                    db, self.request, diagnostics=self.diagnostics, hooks=hooks, services=services,
                    active_messages=None if self.scheduler else self.active_messages,
                ).run()
                self.cancel.check()
                reasoning.flush()
                content.flush()
                title = (
                    fallback_conversation_title(self.active_messages)
                    if self.should_generate_title else ""
                )
            self.finished.emit(output.answer, 0, output.report, title)
        except Cancelled:
            self.error.emit(TurnFailure(FailureKind.CANCELLED, "Generation stopped."))
        except TurnFailure as error:
            self.error.emit(TurnFailure(error.kind, str(error)))
        except Exception as error:
            self.error.emit(TurnFailure(
                FailureKind.WORKER, f"Could not finish the request ({type(error).__name__}). Please retry."
            ))


class ShutdownWorker(QObject):
    finished = Signal()
    error = Signal(str)
    summarizing = Signal(bool)

    def __init__(
        self,
        scheduler: InferenceScheduler,
        conversation_id: int,
        summarize: bool,
        tts: TextToSpeechService | None,
    ):
        super().__init__()
        self.session = active_session()
        self.scheduler = scheduler
        self.conversation_id = conversation_id
        self.summarize = summarize
        self.cleanup_ok = True
        self.tts = tts
        self.cancel = Cancellation(scheduler.on_request)

    @Slot()
    @session_worker
    def run(self) -> None:
        try:
            self.scheduler.shutdown()
        except Exception:
            self.cleanup_ok = False
        try:
            if self.tts:
                self.tts.shutdown()
        except Exception:
            self.cleanup_ok = False
        try:
            with closing(LynxDatabase(self.scheduler.db_path)) as db:
                if self.summarize and self.cleanup_ok:
                    self.summarizing.emit(True)
                    try:
                        with inference_scope(self.cancel):
                            summarize_and_store_current_conversation(
                                db=db,
                                conversation_id=self.conversation_id,
                                max_summary_tokens=250,
                            )
                    except (Cancelled, OSError, ValueError):
                        pass
                    except Exception as error:
                        logging.getLogger(__name__).warning(
                            "Shutdown summary failed (%s)", type(error).__name__
                        )
                    finally:
                        self.summarizing.emit(False)
                db.end_conversation(self.conversation_id)
        except Exception:
            self.cleanup_ok = False
        try:
            stop_llama_server()
        except Exception:
            self.cleanup_ok = False
        self.finished.emit()


class SessionView(QWidget):
    """All private widgets and jobs belong to this one unlock."""

    cleaned = Signal(bool)

    def __init__(self, shell: ProfileWindow | None = None):
        super().__init__(shell)
        self.shell = shell
        self.setObjectName("session")
        self.cleanup_ok = True

        self.setWindowTitle(f"Lynx {__version__}")
        if not shell:
            self.setMinimumSize(720, 460)
        self.resize(900, min(650, self.screen().availableGeometry().height() - 36))

        # Until the startup worker is handed off, there is no view on which
        # the shell can run normal asynchronous shutdown. Unwind locally.
        with ExitStack() as opening:
            opening.callback(self.deleteLater)
            self._build_workspace(opening)
            opening.pop_all()

    def _build_workspace(self, opening: ExitStack) -> None:
        self._session = active_session()
        self.settings = load_settings()
        self.diagnostics = Diagnostics()
        self.db = LynxDatabase()
        opening.callback(self.db.close)
        self.active_conversation_id, self._can_resume = self.db.desktop_conversation()

        # Build only bounded context at launch. The first visit to Chat lays
        # out the full transcript. Subsequent page changes keep it intact.
        self._history_pending = self._can_resume
        self.memory = build_active_memory_from_history(
            self.db.recent_history(self.active_conversation_id)
        )
        self.session_messages_for_summary = self.memory.get_messages()[1:]

        self._threads: dict[QThread, QObject] = {}
        self._turn: tuple[int, int, str] | None = None
        self._cancel: Cancellation | None = None
        self._source_cancel: Cancellation | None = None
        self._reports: dict[int, TurnReport] = {}
        self._choice: ExerciseChoice | None = None
        self.collection_id: str | None = None
        self._restart_requested = False
        self._completed_chats: set[int] = set()
        self._stream_start: int | None = None
        self._stream_end = 0
        self._streamed: list[str] = []
        self._shutdown_started = False
        self._shutdown_complete = False
        self._summarize_on_close = False
        self.summary_timer = QTimer(self)
        self.summary_timer.setSingleShot(True)
        self.summary_timer.timeout.connect(self.skip_summary)
        self.shutting_down = False
        self.selected_file_paths: list[str] = []
        self.voice_enabled = False
        self.tts_events = TtsEventBridge()
        self.tts_events.error.connect(self.on_tts_error)
        self.tts_events.memory_changed.connect(self._on_background_change)
        self.scheduler = InferenceScheduler(
            self.db.db_path,
            on_changed=self.tts_events.memory_changed.emit,
            on_request=self.diagnostics.background_request,
            extract=extract_and_store_facts,
            title=generate_semantic_title,
        )
        opening.callback(self.scheduler.shutdown)
        self.tts_service: TextToSpeechService | None = None

        self.message_spans: dict[int, tuple[int, int]] = {}
        self.desktop = Desktop(self.settings.appearance)
        self.setFont(typeface(Appearance(), 15))
        self.pages = Pages(self.desktop)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.pages)
        self.home = self.desktop.home
        self.chat = self.desktop.chat
        self.footer = self.desktop.footer
        self.setStyleSheet(style_sheet(self.desktop.look))
        self._connect_controls()
        self.preview_context()
        self.refresh_conversation_sidebar()
        self.configure_tts(self.settings, show_unavailable=True)
        if self.tts_service:
            opening.callback(self.tts_service.shutdown)
        self.footer.set_model(self.settings.model_name)
        self.footer.set_status("Starting…", busy=True)
        self.set_input_enabled(False)
        self.show_home()
        self.start_server_in_background()

    def _connect_controls(self) -> None:
        self.home.resume.clicked.connect(self.show_chat)
        self.home.new.clicked.connect(self.start_new_conversation)
        self.home.history.clicked.connect(self.show_history)
        self.home.memory.clicked.connect(self.open_memory_manager)
        self.home.settings.clicked.connect(self.show_settings)
        self.home.exit.clicked.connect(self.request_shutdown)
        self.chat.home.clicked.connect(self.show_home)
        self.chat.settings.clicked.connect(self.show_settings)
        self.mode_selector = self.chat.mode
        self.mode_selector.select_mode(self.settings.reasoning_mode)
        self.sources_button = self.chat.sources
        self.sources_dialog = SourcesDialog(self)
        self.sources_dialog.hide()
        self.sources_dialog.requested.connect(self._launch_source_job)
        self.sources_dialog.selected.connect(self._source_selected)
        self.sources_dialog.stop_requested.connect(self._stop_index)
        self.sources_button.clicked.connect(self.open_sources)
        self._source_selected(None)
        self.chat.actions.clicked.connect(self.show_actions)
        self.chat.transcript.source_clicked.connect(self.open_citation)

        def action(label: str, callback, shortcut: str = "") -> QAction:
            item = QAction(label, self)
            if shortcut:
                item.setShortcut(shortcut)
            item.triggered.connect(callback)
            self.addAction(item)
            return item

        self.appearance_action = action("Appearance", self.open_appearance_dialog)
        self.model_action = action("Model settings", self.open_model_settings_dialog)
        self.memory_action = action("Memory Manager", self.open_memory_manager, "Ctrl+M")
        self.sources_action = action("Sources", self.open_sources, "Ctrl+Shift+S")
        if not self.shell:
            self.exit_action = action("Exit", self.request_shutdown)
            self.exit_action.setShortcuts(["Ctrl+Q", "Alt+F4"])

        self.chat_screen = self.chat.transcript
        self.thinking_label = self.chat.thinking_label
        self.thinking_panel = self.chat.thinking
        self.thinking_panel.textChanged.connect(self._show_thinking)
        panel = self.chat.history
        self.new_chat_button = panel.new_chat
        self.new_chat_button.clicked.connect(self.start_new_conversation)
        self.conversation_search = panel.search
        self.search_limit = 100
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(170)
        self.search_timer.timeout.connect(self.refresh_conversation_sidebar)
        self.conversation_search.textChanged.connect(self._queue_search)
        self.conversation_search.returnPressed.connect(self.refresh_conversation_sidebar)
        self.rename_button = panel.rename
        self.rename_button.clicked.connect(self.rename_conversation)
        self.delete_button = panel.delete
        self.delete_button.clicked.connect(self.delete_conversation)
        self.memory_button = panel.memory
        self.memory_button.clicked.connect(self.open_memory_manager)
        self.conversation_list = panel.conversations
        self.conversation_list.itemClicked.connect(self.open_conversation_item)
        self.conversation_list.itemActivated.connect(self.open_conversation_item)
        self.exit_button = panel.exit
        self.exit_button.clicked.connect(self.request_shutdown)

        self.context_label = self.footer.context
        self.context_timer = QTimer(self)
        self.context_timer.setSingleShot(True)
        self.context_timer.setInterval(120)
        self.context_timer.timeout.connect(self.preview_context)
        composer = self.chat.composer
        self.input_box = composer.input
        self.input_box.textChanged.connect(self._queue_preview)
        self.input_box.returnPressed.connect(self.send_message)
        self.send_button = composer.send
        self.send_button.clicked.connect(self.send_message)
        self.browse_button = composer.attach
        self.browse_button.clicked.connect(self.browse_files)
        self.voice_toggle_button = self.chat.voice
        self.voice_toggle_button.clicked.connect(self.toggle_voice)
        self.stop_generation_button = composer.stop
        self.stop_generation_button.clicked.connect(self.stop_generation)
        self.stop_voice_button = composer.stop_voice
        self.stop_voice_button.clicked.connect(self.stop_voice)
        self.attachment_list = self.chat.attachments
        self.remove_attachment_button = self.chat.remove
        self.remove_attachment_button.clicked.connect(self.remove_selected_attachment)
        self.retry_button = self.footer.retry
        self.retry_button.clicked.connect(self.restart_server_in_background)
        self.skip_summary_button = self.footer.skip
        self.skip_summary_button.clicked.connect(self.skip_summary)
        self.status_label = self.footer.status

    def show_home(self) -> None:
        if self.shutting_down:
            return
        self.desktop.stack.setCurrentWidget(self.home)
        can_resume = bool(self._can_resume or self._turn or self.message_spans
                          or self.input_box.text() or self.selected_file_paths)
        self.home.resume.setEnabled(can_resume)
        self.home.select(self.home.resume if can_resume else self.home.new)

    def show_chat(self) -> None:
        if self.shutting_down:
            return
        self.desktop.stack.setCurrentWidget(self.chat)
        self._ensure_history()
        if self._turn:
            self.stop_generation_button.setFocus()
        elif self.chat.menu.isChecked():
            self.conversation_search.setFocus()
        else:
            self.input_box.setFocus()

    def show_history(self) -> None:
        self.show_chat()
        self.chat.menu.setChecked(True)

    def show_settings(self) -> None:
        self._settings("General")

    def _settings(self, category: str) -> None:
        if not self.shutting_down:
            self.pages.clear_panels()
            self.pages.present(SettingsPage(self._category, category))

    def _category(self, name: str) -> Panel:
        model = ModelSettingsDialog.categories
        if self._turn and name in (*model, "Memory Manager"):
            return information(name, "Finish or stop generation to edit these settings.")
        if name in model:
            editor = ModelSettingsDialog(load_settings(), self, category=name)
            editor.save = self._apply_settings
            return editor
        if name == "Appearance":
            return self._appearance()
        if name == "Diagnostics":
            return self._diagnostics()
        if name == "Memory Manager":
            return self._memory_editor()
        if name == "Sources":
            self.sources_dialog.submit(SourceJob(SourceAction.LIST))
            return self.sources_dialog
        if name == "Privacy & security":
            if self.shell:
                return self.shell.security_panel()
            return information(name, "Profile controls are available after sign-in.")
        if name == "Files & permissions":
            return FilePermissions()
        if name == "About":
            return information(
                name, f"Lynx  {__version__}\nCold Signal  ·  Local desktop assistant\n\n"
                "Qwen3 runs locally through llama.cpp. Piper speech and local embeddings are optional. "
                "Explicit Wikipedia requests send the requested topic online. "
                "Review sources and checks in Actions."
            )
        return General(self.settings, self._general_saved)

    def _general_saved(self, settings: LynxSettings) -> None:
        self.settings = settings

    @Slot()
    def open_sources(self) -> None:
        if self._current_session():
            self.pages.clear_panels()
            self.pages.present(self.sources_dialog)
            self.sources_dialog.submit(SourceJob(SourceAction.LIST))

    def _current_session(self) -> bool:
        """Deferred callbacks from a hidden view cannot join a subsequent unlock."""
        return (not self.shutting_down and not (self._session and self._session.closed)
                and self._session is active_session())

    @Slot(object)
    def _launch_source_job(self, job: SourceJob) -> None:
        if not self._current_session():
            return
        worker = SourceWorker(job)
        self._source_cancel = worker.cancel
        worker.progress.connect(self._source_progress, Qt.ConnectionType.QueuedConnection)
        self._start_worker(worker, self.sources_dialog.updated, self.sources_dialog.failed,
                           foreground=False)

    @Slot(object, int)
    def _source_progress(self, token: Cancellation, count: int) -> None:
        if token is self._source_cancel and self._current_session():
            self.sources_dialog.progress(count)

    @Slot()
    def _stop_index(self) -> None:
        if self._source_cancel:
            self._source_cancel.cancel()

    @Slot(object)
    def _source_selected(self, collection) -> None:
        self.collection_id = collection.id if collection else None
        if self._choice and self._choice.collection_id != self.collection_id:
            self._choice = None
        if collection:
            self.chat.set_source(collection.name, f"{collection.name} · {collection_status(collection)}")
        else:
            self.chat.set_source("", "Sources · No collection selected")

    def _display_report(self, report: TurnReport | None) -> None:
        self.chat.actions.setEnabled(report is not None)
        count = len(report.results) if report else 0
        self.chat.actions.setText(f"Actions · {count}" if count else "Actions")
        if report:
            note = report.decision.explanation + " " + report.template_status
            self.chat.actions.setToolTip(note)
            self.chat.actions.setAccessibleDescription(note)
        else:
            self.chat.actions.setToolTip("Details become available after a completed answer.")

    @Slot()
    def show_actions(self) -> None:
        if not self._reports or self.shutting_down:
            return
        report = self._reports[next(reversed(self._reports))]
        dialog = DetailsDialog(report, self)
        dialog.open_source.connect(self.open_citation)
        self.pages.present(dialog)

    def _report_for(self, handle: str) -> TurnReport | None:
        return next((report for report in self._reports.values() if report.lookup(handle)), None)

    @Slot(str)
    def open_citation(self, handle: str) -> None:
        if self.shutting_down:
            return
        if any(isinstance(worker, SourceWorker) and worker.job.action == SourceAction.OPEN
               for worker in self._threads.values()):
            return
        report = self._report_for(handle)
        if not report:
            self._excerpt_error("This source link has expired. Ask again to refresh it.")
            return
        job = SourceJob(SourceAction.OPEN, report=report, handle=handle)
        self._start_worker(SourceWorker(job), self._show_excerpt, self._excerpt_error,
                           foreground=False)

    @Slot(object)
    def _show_excerpt(self, excerpt: Excerpt) -> None:
        if self.shutting_down:
            return
        report = self._report_for(excerpt.handle)
        if report:
            citation = report.lookup(excerpt.handle)
            self.pages.present(ExcerptDialog(citation.label, excerpt.text, self))
        else:
            self._excerpt_error("This source link has expired.")

    @Slot(str)
    def _excerpt_error(self, message: str) -> None:
        if not self.shutting_down:
            self.pages.present(ExcerptDialog("Source unavailable", message, self))

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and not self.shutting_down:
            if self.pages.back():
                return
            if self.desktop.at_home:
                if self.home.resume.isEnabled():
                    self.show_chat()
            elif self.chat.menu.isChecked():
                self.chat.menu.setChecked(False)
            else:
                self.show_home()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.footer.bars.refresh()

    def _show_thinking(self) -> None:
        visible = not self.thinking_panel.document().isEmpty()
        self.thinking_label.setVisible(visible)
        self.thinking_panel.setVisible(visible)

    def show_diagnostics(self) -> None:
        self._settings("Diagnostics")

    def _diagnostics(self) -> Panel:
        dialog = Panel(self)
        dialog.setFont(self.font())
        dialog.setWindowTitle("Performance diagnostics")
        layout = QVBoxLayout(dialog)
        values = QLabel()
        values.setTextFormat(Qt.TextFormat.PlainText)
        values.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(values)
        layout.addWidget(QLabel("Measurements stay in memory until Lynx closes."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.close)
        layout.addWidget(buttons)
        timer = QTimer(dialog)
        timer.setInterval(500)

        def update() -> None:
            values.setText(self.diagnostics.snapshot().display())

        timer.timeout.connect(update)
        update()
        timer.start()
        dialog.finished.connect(timer.stop)
        return dialog

    def show_file_tool_help(self) -> None:
        self._settings("Files & permissions")

    def _preview_appearance(self, look: Appearance, image: QImage) -> None:
        if look.accent != self.desktop.look.accent:
            self.setStyleSheet(style_sheet(look))
        self.desktop.configure(look, image)

    def open_appearance_dialog(self) -> None:
        self._settings("Appearance")

    def _appearance(self) -> AppearanceDialog:
        original = self.desktop.look
        image = self.desktop.art.image
        dialog = AppearanceDialog(original, image, self)
        dialog.preview_changed.connect(self._preview_appearance)

        def finish(saved: int) -> None:
            if saved:
                self.settings = replace(self.settings, appearance=dialog.value())
            else:
                self._preview_appearance(original, image)

        dialog.finished.connect(finish)
        return dialog

    def open_model_settings_dialog(self) -> None:
        self._settings("Model & reasoning")

    def _apply_settings(self, dialog: ModelSettingsDialog) -> bool:
        old_settings = dialog._original
        new_settings = dialog.get_settings()
        needs_restart = server_restart_required(old_settings, new_settings)
        try:
            save_settings(new_settings)
        except (OSError, ValueError, ProfileError):
            dialog.notice.setText("Settings could not be saved. Check storage permissions and space.")
            return False
        self.settings = new_settings
        if old_settings.reasoning_mode != new_settings.reasoning_mode:
            self.mode_selector.select_mode(new_settings.reasoning_mode)
        self.footer.set_model(new_settings.model_name)
        self.preview_context()
        if any(
            getattr(old_settings, key) != value
            for key, value in new_settings.to_dict().items() if key.startswith("tts_")
        ):
            self.configure_tts(new_settings, show_unavailable=new_settings.tts_enabled)

        if needs_restart:
            if self._cancel:
                # Let the current startup release the scheduler and owned child first.
                self._restart_requested = True
                self._cancel.cancel()
            else:
                self.restart_server_in_background()
        return True

    def configure_tts(
        self,
        settings: LynxSettings,
        *,
        show_unavailable: bool = False,
    ) -> None:
        if self.tts_service is not None:
            self.tts_service.shutdown()
        self.tts_service = TextToSpeechService(
            settings.tts_voice_model,
            volume=settings.tts_volume,
            length_scale=settings.tts_length_scale,
            max_speech_chars=settings.tts_max_speech_chars,
            error_callback=self.tts_events.error.emit,
        )
        self.voice_enabled = settings.tts_enabled
        if self.voice_enabled:
            error = self.tts_service.availability_error()
            if error:
                self.voice_enabled = False
                if show_unavailable:
                    self.append_system_message(f"Voice unavailable: {error}.")
        self.voice_toggle_button.blockSignals(True)
        self.voice_toggle_button.setChecked(self.voice_enabled)
        self._update_voice_button()
        self.voice_toggle_button.blockSignals(False)

    def toggle_voice(self, enabled: bool) -> None:
        if self.tts_service is None:
            return
        if enabled:
            error = self.tts_service.availability_error()
            if error:
                self.voice_toggle_button.setChecked(False)
                self.voice_enabled = False
                self._update_voice_button()
                self.append_error_message(f"Voice unavailable: {error}.")
                return
        else:
            self.tts_service.stop()
        self.voice_enabled = enabled
        self._update_voice_button()
        settings = load_settings()
        settings.tts_enabled = enabled
        try:
            save_settings(settings)
            self.settings = settings
        except (OSError, ValueError):
            self.append_error_message("The voice toggle applies to this session only.")

    def _update_voice_button(self) -> None:
        name = "Voice on" if self.voice_enabled else "Voice off"
        self.voice_toggle_button.setAccessibleName(name)
        self.voice_toggle_button.setToolTip(name + " · Toggle Piper speech")
        self.stop_voice_button.setVisible(self.voice_enabled)

    def stop_voice(self) -> None:
        if self.tts_service is not None:
            self.tts_service.stop()

    def on_tts_error(self, message: str) -> None:
        if self.shutting_down:
            return
        self.voice_enabled = False
        self.voice_toggle_button.setChecked(False)
        self._update_voice_button()
        self.append_error_message(message)

    @Slot(int)
    def _on_background_change(self, chat_id: int) -> None:
        if self.shutting_down:
            return
        self.refresh_conversation_sidebar()
        if chat_id == self.active_conversation_id and not self._turn:
            self.memory = build_active_memory_from_history(self.db.recent_history(chat_id))

    def _start_worker(self, worker: QObject, success, error, *, foreground: bool = True) -> None:
        if isinstance(worker, SourceWorker):
            thread = SourceThread(self, worker)
            self._threads[thread] = worker
            worker.finished.connect(success)
            worker.error.connect(error)
            thread.joined.connect(self._worker_stopped)
            thread.start()
            return
        thread = WorkerThread(self)
        self._threads[thread] = worker
        if foreground:
            self._cancel = worker.cancel
        # QThread emits started on the new thread. The direct slot is a plain
        # blocking job with its own SQLite connection and no Qt event consumers.
        # Keep the signal carrier and its destruction on the GUI thread. Moving
        # the next QObject during native cleanup can deadlock rapid operations.
        thread.started.connect(worker.run, Qt.ConnectionType.DirectConnection)
        worker.finished.connect(success, Qt.ConnectionType.QueuedConnection)
        worker.error.connect(error, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(thread.quit, Qt.ConnectionType.QueuedConnection)
        worker.error.connect(thread.quit, Qt.ConnectionType.QueuedConnection)
        thread.joined.connect(self._worker_stopped)
        thread.start()

    @Slot(object)
    def _worker_stopped(self, thread: WorkerThread) -> None:
        worker = self._threads.pop(thread, None)
        if isinstance(worker, SourceWorker):
            current = worker.job.action == SourceAction.OPEN or self._source_cancel is worker.cancel
            if worker.cancel is self._source_cancel:
                self._source_cancel = None
            try:
                if current and worker.session is self._session and self._current_session():
                    worker.deliver()
            finally:
                worker.release()
        elif worker is not None:
            worker.deleteLater()
        if self.shutting_down and not self._threads:
            if self._shutdown_started:
                try:
                    self.db.close()
                except (*DB_ERRORS, ProfileError, OSError):
                    self.cleanup_ok = False
                self._shutdown_complete = True
                if self.shell:
                    self._discard_session()
                    self.cleaned.emit(self.cleanup_ok and worker.cleanup_ok)
                else:
                    QApplication.quit()
            else:
                self._start_shutdown()

    def _discard_session(self) -> None:
        """Drop references before returning to the catalog, even with deferred Qt deletion."""
        self.input_box.clear()
        self.thinking_panel.clear()
        self.chat_screen.clear()
        self.conversation_search.clear()
        self.conversation_list.clear()
        self.attachment_list.clear()
        self.selected_file_paths.clear()
        self._source_selected(None)
        self._reports.clear()
        self._choice = self._turn = None
        self._streamed.clear()
        self.message_spans.clear()
        self.session_messages_for_summary.clear()
        self.memory.clear()
        self.settings = LynxSettings()
        self.desktop.look = self.desktop.footer.look = Appearance()
        self.desktop.art = Artwork()
        self.tts_service = None
        self._session = None

    def restart_server_in_background(self) -> None:
        if self._cancel or self.shutting_down:
            return
        self._restart_requested = False
        self.retry_button.hide()
        self.set_input_enabled(False)
        self.footer.set_status("Restarting…", busy=True)
        self._start_worker(
            StartServerWorker(self.scheduler, restart=True),
            self.on_server_ready,
            self.on_server_error,
        )

    def _append_role(self, role: str, text: str) -> tuple[int, int]:
        self._ensure_history()
        name = {
            "user": self.settings.user_name or "You",
            "assistant": "Lynx",
            "system": "System",
            "error": "Error",
        }[role]
        span = self.chat_screen.append_message(role, name, text)
        if self.chat_screen.updatesEnabled():
            self.scroll_to_bottom()
        return span

    def append_user_message(self, text: str) -> tuple[int, int]:
        return self._append_role("user", text)

    def append_lynx_message(self, text: str) -> tuple[int, int]:
        return self._append_role("assistant", normalize_display_text(text))

    def append_system_message(self, text: str) -> None:
        self._append_role("system", text)

    def append_error_message(self, text: str) -> None:
        self._append_role("error", text)

    def _queue_search(self) -> None:
        if self.shutting_down:
            return
        self.search_limit = 100
        self.search_timer.start()

    def refresh_conversation_sidebar(self) -> None:
        if not self._current_session():
            return
        self.search_timer.stop()
        query = self.conversation_search.text().strip()
        self.conversation_list.blockSignals(True)
        self.conversation_list.clear()
        active_item = None
        if query:
            matches = self.db.search_conversations(query, self.search_limit + 1)
            for hit in matches[: self.search_limit]:
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.AccessibleTextRole, hit.title)
                item.setData(Qt.ItemDataRole.UserRole, hit.conversation_id)
                item.setData(Qt.ItemDataRole.UserRole + 1, hit.message_id)
                label = search_label(hit, query, self.conversation_list.viewport())
                item.setSizeHint(QSize(0, label.height()))
                self.conversation_list.addItem(item)
                self.conversation_list.setItemWidget(item, label)
            if len(matches) > self.search_limit:
                self.conversation_list.addItem("Show more matches…")
            elif not matches:
                empty = QListWidgetItem("No matches")
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                self.conversation_list.addItem(empty)
        else:
            for conversation in self.db.list_recent_conversations():
                title = conversation.get("title") or "New Conversation"
                date = conversation.get("updated_at") or conversation.get("started_at", "")
                display_time = str(date).replace("T", " ")[:16]
                item = QListWidgetItem(f"{title}\n{display_time}" if display_time else title)
                item.setData(Qt.ItemDataRole.UserRole, conversation["id"])
                self.conversation_list.addItem(item)
                if conversation["id"] == self.active_conversation_id:
                    active_item = item
        if active_item:
            self.conversation_list.setCurrentItem(active_item)
        self.conversation_list.blockSignals(False)

    def start_new_conversation(self) -> None:
        if self.shutting_down or self._turn:
            return
        self.conversation_search.clear()
        chat, _ = self.db.desktop_conversation(new=True)
        if chat != self.active_conversation_id:
            self.load_conversation(chat)
        self.chat.menu.setChecked(False)
        self.show_chat()
        self.refresh_conversation_sidebar()

    def open_conversation_item(self, item: QListWidgetItem) -> None:
        if self._turn or self.shutting_down:
            return
        chat = item.data(Qt.ItemDataRole.UserRole)
        if chat is None:
            self.search_limit += 100
            self.refresh_conversation_sidebar()
            return
        if chat != self.active_conversation_id:
            self.load_conversation(chat)
        if self.chat.history_only:
            self.chat.menu.setChecked(False)
        self.show_chat()
        message_id = item.data(Qt.ItemDataRole.UserRole + 1)
        if message_id:
            self.navigate_to_message(message_id, self.conversation_search.text().strip())

    def navigate_to_message(self, message_id: int, query: str = "") -> None:
        self._ensure_history()
        if message_id not in self.message_spans:
            return
        start, end = self.message_spans[message_id]
        cursor = QTextCursor(self.chat_screen.document())
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        text = cursor.selectedText().replace("\u2029", "\n")
        span = find_span(text, query) if query else None
        if span:
            # QTextCursor offsets count UTF-16 code units, including emoji pairs.
            left, right = span
            end = start + len(text[:right].encode("utf-16-le")) // 2
            start += len(text[:left].encode("utf-16-le")) // 2
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        self.chat_screen.setTextCursor(cursor)
        self.chat_screen.ensureCursorVisible()
        self.chat_screen.setFocus()

    def _selected_chat(self) -> int | None:
        item = self.conversation_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def rename_conversation(self) -> None:
        chat = self._selected_chat()
        if not chat or self._turn or self.shutting_down:
            return
        current = self.db.get_conversation(chat)
        if current:
            prompt = Prompt("Rename conversation", "Title", "Rename", current["title"])

            def rename() -> None:
                self.db.update_conversation_title(
                    chat, prompt.entry.text(), title_source="manual", preserve_manual=False,
                )
                self.refresh_conversation_sidebar()

            present(self, prompt, rename)

    def delete_conversation(self) -> None:
        chat = self._selected_chat()
        if not chat or self._turn or self.shutting_down:
            return
        prompt = Prompt(
            "Delete conversation?",
            "Permanently delete this conversation, messages and summaries? "
            "Saved facts remain in Memory Manager without a source link.", "Delete",
        )
        present(self, prompt, lambda: self._delete(chat))

    def _delete(self, chat: int) -> None:
        self.db.delete_conversation(chat)
        self._completed_chats.discard(chat)
        if self.active_conversation_id == chat:
            self.stop_voice()
            next_chat, self._can_resume = self.db.desktop_conversation()
            self.load_conversation(next_chat)
        self.conversation_search.clear()
        self.refresh_conversation_sidebar()

    def open_memory_manager(self) -> None:
        if self._turn or self.shutting_down:
            return
        self.pages.clear_panels()
        self.pages.present(self._memory_editor())

    def _memory_editor(self) -> MemoryManager:
        dialog = MemoryManager(self.db, self)
        self.tts_events.memory_changed.connect(dialog.refresh)
        dialog.finished.connect(lambda: self._after_memory(dialog))
        return dialog

    def _after_memory(self, dialog: MemoryManager) -> None:
        self.tts_events.memory_changed.disconnect(dialog.refresh)
        if self.shutting_down:
            return
        if dialog.source_target:
            self.show_chat()
            chat, message = dialog.source_target
            self.conversation_search.clear()
            if self.active_conversation_id != chat:
                self.load_conversation(chat)
            if message:
                self.navigate_to_message(message)
            self.refresh_conversation_sidebar()
        # Rebuild only automatic context, leaving the displayed transcript and draft intact.
        messages = self.db.recent_history(self.active_conversation_id)
        self.memory = build_active_memory_from_history(messages)
        self.session_messages_for_summary = self.memory.get_messages()[1:]
        self.preview_context()

    def _ensure_history(self) -> None:
        if self._history_pending:
            self._history_pending = False
            self.load_conversation(self.active_conversation_id, clear_attachments=False)

    def load_conversation(
        self,
        conversation_id: int,
        *,
        clear_attachments: bool = True,
    ) -> None:
        if self._turn or self.shutting_down:
            return
        conversation = self.db.get_conversation(conversation_id)
        if conversation is None:
            self.append_error_message(
                f"Could not open conversation {conversation_id}: it no longer exists."
            )
            return

        self._history_pending = False
        self._choice = None
        messages = self.db.get_conversation_messages(conversation_id)
        visible_messages = [
            message for message in messages if message.get("role") in {"user", "assistant"}
        ]

        self.active_conversation_id = conversation_id
        recallable = [message for message in visible_messages if message["recall_allowed"]]
        self.memory = build_active_memory_from_history(recallable)
        self.session_messages_for_summary = [
            {"role": message["role"], "content": message["content"]} for message in recallable
        ]
        self.message_spans.clear()
        self.chat_screen.clear()
        self.thinking_panel.clear()
        if clear_attachments:
            self.input_box.clear()
            self.clear_attachments()
        self._reports = {message["id"]: self._reports[message["id"]] for message in visible_messages
                         if message["id"] in self._reports}
        self._display_report(next(reversed(self._reports.values()), None))

        self.chat_screen.setUpdatesEnabled(False)
        self.chat_screen.document().setLayoutEnabled(False)
        try:
            for message in visible_messages:
                append = (
                    self.append_user_message
                    if message["role"] == "user"
                    else self.append_lynx_message
                )
                self.message_spans[message["id"]] = append(message["content"])
                if report := self._reports.get(message["id"]):
                    for citation in report.citations:
                        self.chat_screen.append_source(citation.handle, citation.label)
        finally:
            self.chat_screen.document().setLayoutEnabled(True)
            self.chat_screen.setUpdatesEnabled(True)
        self.scroll_to_bottom()
        self.preview_context()

    def _queue_preview(self) -> None:
        if not self._turn and not self.shutting_down:
            self.context_timer.start()

    def preview_context(self) -> None:
        if self._turn or not self._current_session():
            return
        messages = self.memory.get_messages()
        draft = self.input_box.text()
        if draft:
            messages.append({"role": "user", "content": draft})
        estimate = conservative_tokens(messages)
        self.on_context_update(
            estimate,
            self.settings.context_size,
            response_reserve(self.settings),
            True,
            0,
        )

    @Slot(int, int, int, bool, int)
    def on_context_update(
        self,
        used: int,
        window: int,
        reserve: int,
        estimated: bool,
        omitted: int,
    ) -> None:
        prefix = "≈" if estimated else ""
        note = (f"{100 * used / window:.1f}% of context. {reserve:,} tokens reserved for the "
                f"reply. {omitted} older items omitted.")
        if estimated:
            note += " Conservative estimate. Tool results and attachments are counted on Send."
        self.footer.set_context(f"CONTEXT   {prefix}{used:,} / {window:,}", note, used / window)

    def browse_files(self) -> None:
        picker = PathPicker("Attach files to the next message", multiple=True)
        present(self, picker, lambda: self._attach(picker.paths))

    def _attach(self, file_paths: list[str]) -> None:
        available_slots = ATTACHMENT_MAX_FILES - len(self.selected_file_paths)
        new_paths = [path for path in file_paths if path not in self.selected_file_paths]
        accepted_paths = new_paths[:available_slots]
        self.selected_file_paths.extend(accepted_paths)
        self.refresh_attachment_list()

        if len(new_paths) > len(accepted_paths):
            self.append_error_message(
                f"At most {ATTACHMENT_MAX_FILES} files can be attached to one message."
            )

    def remove_selected_attachment(self) -> None:
        selected_rows = sorted(
            {index.row() for index in self.attachment_list.selectedIndexes()},
            reverse=True,
        )
        for row in selected_rows:
            del self.selected_file_paths[row]
        self.refresh_attachment_list()

    def refresh_attachment_list(self) -> None:
        self.attachment_list.clear()
        for file_path in self.selected_file_paths:
            path = Path(file_path)
            item = QListWidgetItem(path.name)
            item.setToolTip(html.escape(str(path)))
            self.attachment_list.addItem(item)
        has_attachments = bool(self.selected_file_paths)
        self.attachment_list.setVisible(has_attachments)
        self.remove_attachment_button.setVisible(has_attachments)
        self.chat.search_attachments.setVisible(has_attachments)
        if not has_attachments:
            self.chat.search_attachments.setChecked(False)

    def clear_attachments(self) -> None:
        self.selected_file_paths.clear()
        self.refresh_attachment_list()

    @Slot(str, bool)
    def on_attachment_notice(self, message: str, is_error: bool) -> None:
        if is_error:
            self.append_error_message(f"Attachment: {message}")
        else:
            self.append_system_message(f"Attachment: {message}")

    def scroll_to_bottom(self) -> None:
        scrollbar = self.chat_screen.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def set_input_enabled(self, enabled: bool) -> None:
        # A loading model only gates Send. A live turn owns its chat and attachments.
        editable = not self._turn and not self.shutting_down
        for control in (
            self.input_box, self.browse_button, self.remove_attachment_button,
            self.chat.search_attachments,
            self.new_chat_button, self.home.new, self.conversation_list,
            self.conversation_search, self.rename_button, self.delete_button,
            self.memory_action, self.memory_button, self.home.memory, self.model_action,
        ):
            control.setEnabled(editable)
        self.retry_button.setEnabled(enabled)
        self.send_button.setEnabled(enabled)
        self.send_button.setVisible(not self._turn)
        self.stop_generation_button.setVisible(bool(self._turn))

    def _focus_draft(self) -> None:
        if not self.pages.current and not self.desktop.at_home and not self.chat.menu.isChecked():
            self.input_box.setFocus()

    def start_server_in_background(self) -> None:
        self._start_worker(
            StartServerWorker(self.scheduler), self.on_server_ready, self.on_server_error
        )

    @Slot()
    def on_server_ready(self) -> None:
        self._cancel = None
        if self.shutting_down:
            return
        if self._restart_requested:
            self.restart_server_in_background()
            return
        self.scheduler.wake()
        self.retry_button.hide()
        self.footer.set_status("Ready")
        self.set_input_enabled(True)
        self._focus_draft()

    @Slot(str)
    def on_server_error(self, error: str) -> None:
        self._cancel = None
        if self._restart_requested:
            self.restart_server_in_background()
            return
        if not self.shutting_down:
            self.retry_button.show()
            self.footer.set_status("Model unavailable")
            self.append_error_message(error)
            self.set_input_enabled(True)

    def send_message(self) -> None:
        if self.shutting_down or self._turn or self._cancel:
            return
        text = self.input_box.text()
        if not text.strip():
            return
        self._ensure_history()
        self.diagnostics.begin()
        chat = self.active_conversation_id
        try:
            message_id = self.db.save_message(chat, "user", text)
        except DB_ERRORS:
            self.diagnostics.finish(interrupted=True)
            self.append_error_message("Could not store this message. Check database access.")
            return
        self.context_timer.stop()
        self._turn = (chat, message_id, text)
        self.thinking_panel.clear()
        self.input_box.clear()
        self.set_input_enabled(False)
        self.footer.set_status("Generating…", busy=True)
        self.message_spans[message_id] = self.append_user_message(text)
        self.memory.add_user_message(text)
        self.session_messages_for_summary.append({"role": "user", "content": text})
        self.refresh_conversation_sidebar()
        conversation = self.db.get_conversation(chat) or {}
        worker = SendMessageWorker(
            user_message=text,
            active_messages=self.memory.get_messages(),
            conversation_id=chat,
            current_message_id=message_id,
            attachment_paths=self.selected_file_paths,
            should_generate_title=(
                conversation.get("title") == "New Conversation"
                and conversation.get("title_source") != "manual"
            ),
            scheduler=self.scheduler,
            diagnostics=self.diagnostics,
            settings=replace(self.settings, reasoning_mode=self.mode_selector.currentData()),
            collection_id=self.collection_id,
            search_attachments=self.chat.search_attachments.isChecked(),
            choice=self._choice,
        )
        self._choice = None
        worker.phase_changed.connect(self._on_phase)
        worker.attachment_notice.connect(self.on_attachment_notice)
        worker.reasoning_update.connect(self.on_reasoning_update)
        worker.content_update.connect(self.on_content_update)
        worker.context_update.connect(self.on_context_update)
        self.stop_generation_button.setEnabled(True)
        self._start_worker(worker, self.on_answer_ready, self.on_answer_error)

    @Slot(str)
    def _on_phase(self, phase: str) -> None:
        if self._turn and not self.shutting_down and self._cancel and not self._cancel.event.is_set():
            self.footer.set_status(phase, busy=True)

    def stop_generation(self) -> None:
        if self._cancel and self._turn and not self.shutting_down:
            self.stop_generation_button.setEnabled(False)
            self.footer.set_status("Stopping generation…", busy=True)
            self._cancel.cancel()

    @Slot(str)
    def on_content_update(self, text: str) -> None:
        if (
            not self._turn
            or self._turn[0] != self.active_conversation_id
            or self.shutting_down
            or not text
            or self._cancel.event.is_set()
        ):
            return
        bar = self.chat_screen.verticalScrollBar()
        follow = bar.maximum() - bar.value() < 8
        if self._stream_start is None:
            self._stream_start, self._stream_end = self.chat_screen.append_message(
                "assistant", "Lynx", ""
            )
        # Qt treats CRLF as one paragraph only when both characters arrive
        # together. Keep the raw chunks for comparison with the final reply.
        split_crlf = (
            bool(self._streamed) and self._streamed[-1].endswith("\r") and text.startswith("\n")
        )
        self._stream_end = self.chat_screen.insert_reply(
            self._stream_end, self._stream_end, text[1:] if split_crlf else text
        )
        self._streamed.append(text)
        if text.strip():
            self.diagnostics.visible()
        if follow:
            self.scroll_to_bottom()

    def _finish_stream(self, answer: str | None = None) -> tuple[int, int] | None:
        span = None
        if answer is not None:
            if self._stream_start is None:
                span = self.append_lynx_message(answer)
            else:
                if "".join(self._streamed) != answer:
                    self._stream_end = self.chat_screen.insert_reply(
                        self._stream_start, self._stream_end, answer
                    )
                span = self._stream_start, self._stream_end
        self._stream_start = None
        self._streamed.clear()
        self.stop_generation_button.setEnabled(False)
        return span

    @Slot(str)
    def on_reasoning_update(self, reasoning_delta: str) -> None:
        """Append only model-emitted reasoning delivered through a Qt signal."""

        if (
            not reasoning_delta
            or self.shutting_down
            or (self._cancel and self._cancel.event.is_set())
        ):
            return
        cursor = self.thinking_panel.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        cursor.insertText(reasoning_delta)
        self.thinking_panel.setTextCursor(cursor)
        scrollbar = self.thinking_panel.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    @Slot(str, int, object, str)
    def on_answer_ready(
        self,
        answer: str,
        facts_extracted_count: int = 0,
        report: TurnReport | None = None,
        generated_title: str = "",
        *,
        file_tool_title: str = "",
    ) -> None:
        if self.shutting_down or (self._cancel and self._cancel.event.is_set()):
            self.on_answer_error(TurnFailure(FailureKind.CANCELLED, "Generation stopped."))
            return
        self._ensure_history()
        answer = normalize_display_text(answer)
        chat, message_id, text = self._turn or (self.active_conversation_id, None, "")
        self._turn = None
        self._cancel = None
        tool_turn = bool(file_tool_title or report and (report.results or report.clarification))
        # The personal reply is a view of existing user evidence. It must
        # not later become a second source, including via a summary.
        generated_evidence = bool(report and (report.citations or report.personal))
        extract = bool(
            message_id
            and may_contain_facts(text)
            and (not tool_turn or report and report.personal)
            and not extract_wikipedia_query(text)
        )
        title = bool(message_id and generated_title and not tool_turn and not trivial_message(text))
        reply_id = None
        try:
            reply_id = self.db.save_message(
                chat, "assistant", answer, reply_to=message_id, extract=extract, title=title,
                recall=not generated_evidence,
            )
            self._completed_chats.add(chat)
            if generated_title:
                self.db.update_conversation_title(chat, generated_title)
            if extract or title:
                self.scheduler.wake()
        except (*DB_ERRORS, ValueError):
            self.append_error_message("Could not save the assistant response.")
        self.refresh_conversation_sidebar()
        if chat == self.active_conversation_id:
            if not (report and report.clarification):
                self.clear_attachments()
            if not generated_evidence:
                self.memory.add_assistant_message(answer)
                self.session_messages_for_summary.append({"role": "assistant", "content": answer})
            span = self._finish_stream(answer)
            self.diagnostics.visible()
            if reply_id and span:
                self.message_spans[reply_id] = span
                if report:
                    if report.choice and report.choice.collection_id == self.collection_id:
                        self._choice = report.choice
                    self._reports[reply_id] = replace(report, choice=None)
                    if len(self._reports) > 32:
                        self._reports.pop(next(iter(self._reports)))
                    self._display_report(report)
                    for citation in report.citations:
                        self.chat_screen.append_source(citation.handle, citation.label)
            if self.voice_enabled and self.tts_service is not None:
                try:
                    self.tts_service.speak(answer)
                except Exception as error:
                    self.on_tts_error(f"Voice output unavailable: {error}")
        self.diagnostics.finish()
        self.retry_button.hide()
        self.footer.set_status("Ready")
        self.set_input_enabled(True)
        self._focus_draft()
        self.thinking_panel.clear()
        if report and self.diagnostics.snapshot().prompt_tokens is None:
            self.preview_context()

    @Slot(object)
    def on_answer_error(self, failure: TurnFailure) -> None:
        self.diagnostics.finish(interrupted=True)
        error = str(failure)
        if self._stream_start is not None:
            error += " Partial text was not saved."
        if self._turn:
            _, message_id, text = self._turn
            if failure.kind == FailureKind.CONTEXT:
                self.db.exclude_from_recall(message_id)
                self.memory = build_active_memory_from_history(
                    self.db.recent_history(self.active_conversation_id)
                )
            self.input_box.setText(text)
        self._finish_stream()
        self._cancel = None
        self._turn = None
        self.thinking_panel.clear()
        if not self.shutting_down:
            if failure.kind == FailureKind.CANCELLED:
                self.append_system_message(error)
            else:
                if failure.kind == FailureKind.MODEL:
                    self.retry_button.show()
                self.append_error_message(error)
            self.footer.set_status("Ready" if self.retry_button.isHidden() else "Request failed")
            self.set_input_enabled(True)
            self._focus_draft()

    @Slot()
    def request_shutdown(self) -> None:
        if self.shutting_down:
            return
        if self.shell:
            self.shell.request_exit()
            return
        self.shutdown(locking=False)

    def shutdown(self, *, locking: bool) -> None:
        if self.shutting_down:
            if locking:
                self._summarize_on_close = False
                self.skip_summary()
            return
        self.shutting_down = True
        self.sources_dialog.retire()
        self.pages.clear_panels()
        self.context_timer.stop()
        self.search_timer.stop()
        self.set_input_enabled(False)
        self.exit_button.setEnabled(False)
        self.stop_generation_button.setEnabled(False)
        self.voice_toggle_button.setEnabled(False)
        self.stop_voice_button.setEnabled(False)
        self.desktop.stack.setEnabled(False)
        self.retry_button.hide()
        self.footer.set_status("Stopping workers…", busy=True)
        self._summarize_on_close = (
            not locking and self._cancel is None and self.active_conversation_id in self._completed_chats
        )
        self.scheduler.request_shutdown()
        if locking:
            try:
                self.stop_voice()
            except Exception:
                self.cleanup_ok = False
        for worker in self._threads.values():
            if isinstance(worker, SourceWorker):
                worker.cancel.cancel()
        if self._cancel:
            self._cancel.cancel()
        if not self._threads:
            self._start_shutdown()

    def _start_shutdown(self) -> None:
        self._shutdown_started = True
        self.footer.set_status("Stopping local services…", busy=True)
        worker = ShutdownWorker(
            self.scheduler,
            self.active_conversation_id,
            self._summarize_on_close,
            self.tts_service,
        )
        worker.summarizing.connect(self._summary_state)
        self._start_worker(worker, self.finish_shutdown, self.finish_shutdown)

    @Slot(bool)
    def _summary_state(self, active: bool) -> None:
        self.skip_summary_button.setVisible(active)
        if active:
            self.footer.set_status("Summarizing the session…", busy=True)
            self.summary_timer.start(SUMMARY_DEADLINE_MS)
        else:
            self.summary_timer.stop()
            self.footer.set_status("Closing Lynx…", busy=True)

    @Slot()
    def skip_summary(self) -> None:
        if self._shutdown_started and self._cancel:
            self._cancel.cancel()
            self._summary_state(False)

    @Slot()
    def finish_shutdown(self) -> None:
        self._cancel = None
        self._summary_state(False)

    def closeEvent(self, event) -> None:
        # Qt sends a final close event from QApplication.quit(). Only accept
        # it once the last worker has exited and the database is closed.
        if self._shutdown_complete:
            event.accept()
            return
        event.ignore()
        self.request_shutdown()


class LynxMainWindow(ProfileWindow):
    def __init__(self, store=None):
        super().__init__(SessionView, store)


def main() -> None:
    if "--version" in sys.argv[1:]:
        print(f"Lynx {__version__}")
        return
    protect_process()
    app = QApplication(sys.argv)
    app.setApplicationName("Lynx")
    app.setApplicationVersion(__version__)
    window = LynxMainWindow()
    window.showFullScreen()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
