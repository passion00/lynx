"""Serialize CPU inference with interruptible, bounded background batches."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from functools import partial
from pathlib import Path

from lynx_core.conversation_titles import generate_semantic_title
from lynx_core.database import LynxDatabase
from lynx_core.everyday import identify_choice
from lynx_core.fact_extractor import extract_and_store_facts
from lynx_core.memory_text import fold
from lynx_core.personal_memory import question, tentative_statement
from lynx_core.personal_claims import declarations
from lynx_core.profile_storage import active_session, session_worker
from lynx_core.model_http import (
    Cancellation,
    Cancelled,
    check_cancelled,
    inference_scope,
)

LOGGER = logging.getLogger(__name__)
_TRIVIAL = re.compile(
    r"(hi|hello|hey|hey there|good (morning|evening|night)|merhaba|selam|gunaydin|"
    r"yes|no|ok(ay)?|sure|thanks?( you)?|thank you|tesekkurler|sag ol|evet|hayir|"
    r"tamam|bye|goodbye|gorusuruz)( lynx)?"
)


def trivial_message(text: str) -> bool:
    clean = " ".join(re.findall(r"\w+", fold(text)))
    return not clean or bool(_TRIVIAL.fullmatch(clean))


def may_contain_facts(text: str) -> bool:
    """Skip simple questions and acknowledgements, retain mixed statements."""
    if trivial_message(text) or identify_choice(text) or tentative_statement(text):
        return False
    if question(text) and not declarations(text):
        return False
    clean = fold(text.strip())
    return not (
        clean.endswith("?")
        and not re.search(r"[.!;\n]", clean)
        and not re.search(r"\b(my .+ is|i am|i like|i prefer|benim .+ adi|adim)\b", clean)
    )


class InferenceScheduler:
    """One foreground owner or one background thread, never both.

    The memory queue contains at most batch_size ID pairs. SQLite flags survive
    preemption, a full batch or shutdown without retaining extra copies of chat.
    """

    def __init__(
        self,
        db_path: Path | None,
        *,
        batch_size: int = 8,
        on_changed: Callable[[int], None] | None = None,
        on_request: Callable[[], None] | None = None,
        extract: Callable = extract_and_store_facts,
        title: Callable = generate_semantic_title,
    ):
        self.session = active_session()
        self.db_path = db_path
        self.batch_size = max(1, min(batch_size, 32))
        self.on_changed = on_changed
        self.on_request = on_request
        self.extract = (
            partial(extract, strict=True) if extract is extract_and_store_facts else extract
        )
        self.title = title
        self._condition = threading.Condition()
        self._foreground: Cancellation | None = None
        self._waiting = 0
        self._background: Cancellation | None = None
        self._worker: threading.Thread | None = None
        self._closed = False
        self._pending = False

    @property
    def idle(self) -> bool:
        with self._condition:
            return not (self._foreground or self._background or self._waiting or self._pending)

    @contextmanager
    def foreground(self, cancel: Cancellation) -> Iterator[None]:
        """Called on an inference worker, never wait on the UI thread."""
        with self._condition:
            self._waiting += 1
            try:
                if self._background:
                    self._background.cancel()
                    self._pending = True
                self._condition.wait_for(
                    lambda: self._closed or (not self._background and not self._foreground)
                )
                if self._closed:
                    raise Cancelled
                self._foreground = cancel
            finally:
                self._waiting -= 1
        try:
            with inference_scope(cancel):
                yield
        finally:
            with self._condition:
                self._foreground = None
                self._condition.notify_all()

    def wake(self) -> None:
        with self._condition:
            if self._closed:
                return
            self._pending = True
            if not self._worker:
                self._worker = threading.Thread(
                    target=self._run, name="lynx-background", daemon=True
                )
                self._worker.start()
            self._condition.notify_all()

    def request_shutdown(self) -> None:
        """Stop accepting work and interrupt both owners without joining on the UI."""
        with self._condition:
            self._closed = True
            self._pending = False
            for token in (self._background, self._foreground):
                if token:
                    token.cancel()
            self._condition.notify_all()

    def shutdown(self) -> None:
        self.request_shutdown()
        if self._worker is not None:
            self._worker.join()

    @session_worker
    def _run(self) -> None:
        after_id = 0
        while True:
            with self._condition:
                self._condition.wait_for(
                    lambda: (
                        self._closed
                        or (self._pending and not self._foreground and not self._waiting)
                    )
                )
                if self._closed:
                    return
                self._pending = False
                self._background = cancel = Cancellation(self.on_request)
            more = False
            try:
                with inference_scope(cancel), closing(LynxDatabase(self.db_path)) as db:
                    batch = db.connection.execute(
                        """SELECT id, conversation_id FROM messages
                           WHERE (needs_facts OR needs_title) AND recall_allowed=1 AND id>?
                           ORDER BY id LIMIT ?""",
                        (
                            after_id,
                            self.batch_size,
                        ),
                    ).fetchall()
                    for row in batch:
                        cancel.check()
                        self._process(db, row["id"], row["conversation_id"])
                    more = len(batch) == self.batch_size
                    after_id = batch[-1]["id"] if more else 0
            except Cancelled:
                # The unfinished step remains marked on the original user row.
                after_id = 0
                more = True
            except Exception as error:
                after_id = 0
                LOGGER.warning("Background batch stopped (%s)", type(error).__name__)
            finally:
                with self._condition:
                    self._background = None
                    self._pending = not self._closed and (self._pending or more)
                    self._condition.notify_all()

    def _process(self, db: LynxDatabase, message_id: int, chat_id: int) -> None:
        row = db.connection.execute(
            """SELECT content, needs_facts, needs_title FROM messages
               WHERE id=? AND conversation_id=? AND role='user' AND recall_allowed=1""",
            (message_id, chat_id),
        ).fetchone()
        if not row:
            return
        if row["needs_facts"]:
            # Retry a failed extraction on the next wake, never spin on a
            # malformed message or hold up titles for unrelated conversations.
            state = 0
            try:
                self.extract(db, row["content"], chat_id, message_id)
            except Cancelled:
                raise
            except Exception as error:
                LOGGER.warning("Deferred extraction failed (%s)", type(error).__name__)
                state = 2 if row["needs_facts"] == 1 else 0
            check_cancelled()
            with db.connection:
                db.connection.execute(
                    "UPDATE messages SET needs_facts=? WHERE id=?", (state, message_id)
                )
        if row["needs_title"]:
            check_cancelled()
            chat = db.get_conversation(chat_id)
            title = None
            if chat and chat["title_source"] != "manual":
                messages = db.connection.execute(
                    """SELECT role, content FROM messages WHERE conversation_id=?
                       AND id>=? AND recall_allowed=1 ORDER BY id LIMIT 2""",
                    (chat_id, message_id),
                ).fetchall()
                if len(messages) == 2:
                    title = self.title([dict(item) for item in messages]).title
            check_cancelled()
            with db.connection:
                if title:
                    db.connection.execute(
                        """UPDATE conversations SET title=? WHERE id=? AND title_source!='manual'
                           AND EXISTS(SELECT 1 FROM messages WHERE id=? AND recall_allowed=1)""",
                        (title, chat_id, message_id),
                    )
                db.connection.execute(
                    "UPDATE messages SET needs_title=0 WHERE id=?", (message_id,)
                )
        if self.on_changed:
            self.on_changed(chat_id)
