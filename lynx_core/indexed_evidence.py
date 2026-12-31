"""Read authorized unranked rows and verify the inventory's coverage at the index boundary."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from lynx_core.document_access import unavailable
from lynx_core.document_search import complete_record_line
from lynx_core.document_store import DocumentStore
from lynx_core.model_http import Cancellation
from lynx_core.record_evidence import SourceRecord
from lynx_core.turn_types import FailureKind, TurnFailure


def _incomplete() -> TurnFailure:
    return TurnFailure(FailureKind.AMBIGUOUS, "Which complete records and changes should I use?")


class IndexedEvidence:
    """One pass, using the turn's store, authority, cancellation and collection epochs."""

    def __init__(self, store: DocumentStore, collections: list[str], named: set[str],
                 cancel: Cancellation, checked: set[tuple[str, str]]) -> None:
        self.store = store
        self.collections = tuple(collections)
        self.named = named
        self.cancel = cancel
        self.checked = checked

    def __iter__(self) -> Iterator[SourceRecord]:
        # The store authorizes each collection and supplies every line. Verify
        # its stream against the original passage boundaries as well. In
        # particular a dropped final line must not renumber the inventory or
        # silently remove the only correction, even in an unranked passage.
        for collection in self.collections:
            rows = iter(self.store.record_inventory([collection], self.named, self.cancel))
            current = next(rows, None)
            documents = self.store.connection.execute(
                """SELECT revision, relative FROM documents
                   WHERE collection_id=? ORDER BY relative""", (collection,),
            )
            for revision, relative in documents:
                self.cancel.check()
                if self.named and Path(relative).name not in self.named:
                    continue
                passages = self.store.connection.execute(
                    "SELECT id, text FROM passages WHERE revision=? ORDER BY position", (revision,),
                )
                for passage, original in passages:
                    self.cancel.check()
                    position = 0
                    for raw in original.splitlines():
                        if not (line := raw.strip()):
                            continue
                        position += 1
                        if current != (collection, revision, passage, line):
                            raise _incomplete()
                        yield SourceRecord((collection, revision, passage), position, line)
                        current = next(rows, None)
            if current is not None:
                raise _incomplete()

    def validate(self, record: SourceRecord) -> None:
        """Check splits and the lifetime of any additional, unranked evidence."""
        self.cancel.check()
        collection, revision, passage = record.source
        if not complete_record_line(self.store.connection, revision, passage, record.position):
            raise _incomplete()
        if (collection, revision) not in self.checked:
            row = self.store.connection.execute(
                """SELECT d.*, c.root, c.directory, c.identity
                   FROM documents d JOIN collections c ON d.collection_id=c.id
                   WHERE c.enabled AND c.id=? AND d.revision=?""", (collection, revision),
            ).fetchone()
            if not row:
                raise unavailable()
            try:
                self.store._fresh(row, self.cancel, "document_search")
            except TurnFailure as error:
                raise unavailable() from error
            self.checked.add((collection, revision))
