"""Opt-in, incremental CPU vector search via a user-managed loopback endpoint."""

from __future__ import annotations

import json
import logging
import math
import struct
from collections.abc import Callable
from contextlib import closing
from time import monotonic
from urllib.parse import urlsplit

import requests

from lynx_core.profile_storage import DB_ERRORS
from lynx_core.database import LynxDatabase
from lynx_core.model_http import check_cancelled
from lynx_core.settings import LynxSettings

LOGGER = logging.getLogger(__name__)
BATCH_SIZE = 8
MAX_DIMENSIONS = 8192
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MIN_SIMILARITY = 0.78


def validate_endpoint(endpoint: str) -> None:
    url = urlsplit(endpoint)
    if (
        url.scheme not in {"http", "https"}
        or url.hostname not in {"127.0.0.1", "::1", "localhost"}
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or not url.port
        or "\\" in endpoint
        or any(char.isspace() for char in endpoint)
    ):
        raise ValueError("Choose a loopback embedding URL with an explicit port")


def _unit(values: list[float]) -> tuple[float, ...]:
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_DIMENSIONS:
        raise ValueError("Invalid embedding size")
    if not all(type(v) in (float, int) and math.isfinite(v) for v in values):
        raise ValueError("Invalid embedding values")
    length = math.hypot(*values)
    if not math.isfinite(length) or length == 0:
        raise ValueError("Invalid embedding norm")
    return tuple(v / length for v in values)


class LocalEmbeddings:
    def __init__(self, settings: LynxSettings, *, request_post: Callable | None = None):
        self.settings = settings
        self.request_post = request_post

    def _embed(self, texts: list[str]) -> list[tuple[float, ...]]:
        endpoint = self.settings.embedding_endpoint
        validate_endpoint(endpoint)
        check_cancelled()
        payload = {"input": texts, "model": self.settings.embedding_model}
        with requests.Session() as session:
            session.trust_env = False  # Never route private memories through an HTTP proxy.
            post = self.request_post or session.post
            deadline = monotonic() + 3.5
            with closing(
                post(
                    endpoint,
                    json=payload,
                    timeout=(0.5, 3.0),
                    allow_redirects=False,
                    stream=True,
                )
            ) as response:
                if response.status_code != 200:
                    raise ValueError("Embedding service unavailable")
                body = bytearray()
                for chunk in response.iter_content(65_536):
                    check_cancelled()
                    if monotonic() > deadline or len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise ValueError("Embedding response exceeded limits")
                    body.extend(chunk)
            data = json.loads(body)["data"]
        if not isinstance(data, list) or len(data) != len(texts):
            raise ValueError("Missing embedding")
        if any(
            not isinstance(item, dict) or type(item.get("index")) is not int for item in data
        ):
            raise ValueError("Invalid embedding index")
        ordered = sorted(data, key=lambda item: item["index"])
        if [item["index"] for item in ordered] != list(range(len(texts))):
            raise ValueError("Invalid embedding index")
        vectors = [_unit(item["embedding"]) for item in ordered]
        if len({len(v) for v in vectors}) != 1:
            raise ValueError("Inconsistent dimensions")
        return vectors

    def scores(self, db: LynxDatabase, query: str) -> dict[int, float]:
        if not self.settings.semantic_enabled or not query.strip():
            return {}
        try:
            return self._scores(db, query)
        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
            OSError,
            *DB_ERRORS,
            OverflowError,
            RecursionError,
            struct.error,
        ) as error:
            LOGGER.info("Using lexical memory (%s)", type(error).__name__)
            return {}

    def _scores(self, db: LynxDatabase, query: str) -> dict[int, float]:
        provider = f"{self.settings.embedding_endpoint}\n{self.settings.embedding_model}"
        missing = db.connection.execute(
            """
            SELECT f.id, f.fact, f.updated_at FROM facts f LEFT JOIN fact_embeddings e
                ON e.fact_id=f.id AND e.provider=?
            WHERE f.is_active=1 AND e.fact_id IS NULL
            ORDER BY f.id DESC LIMIT ?
        """,
            (provider, BATCH_SIZE),
        ).fetchall()
        if (
            not missing
            and not db.connection.execute(
                "SELECT 1 FROM fact_embeddings WHERE provider=? LIMIT 1", (provider,)
            ).fetchone()
        ):
            return {}
        # One batch request per turn, including the ephemeral query vector.
        needle, *new = self._embed([query, *(row["fact"] for row in missing)])
        check_cancelled()
        with db.connection:
            for row, vector in zip(missing, new, strict=True):
                # Recheck content inside the write statement after the network call.
                db.connection.execute(
                    """
                    INSERT OR REPLACE INTO fact_embeddings(fact_id, provider, vector)
                    SELECT id, ?, ? FROM facts WHERE id=? AND fact=? AND updated_at IS ? AND is_active=1
                """,
                    (
                        provider,
                        struct.pack(f"<{len(vector)}f", *vector),
                        row["id"],
                        row["fact"],
                        row["updated_at"],
                    ),
                )
        scores: dict[int, float] = {}
        unpacker = struct.Struct(f"<{len(needle)}f")
        dimension_changed = False
        for row in db.connection.execute(
            "SELECT fact_id, vector FROM fact_embeddings WHERE provider=?", (provider,)
        ):
            check_cancelled()
            if len(row["vector"]) != unpacker.size:
                dimension_changed = True
                continue
            similarity = math.sumprod(needle, unpacker.unpack(row["vector"]))
            if MIN_SIMILARITY <= similarity <= 1.00001:
                scores[row["fact_id"]] = min(1.0, similarity)
        if dimension_changed:
            # A service can replace its model without changing its URL or alias.
            # Refill incompatible entries incrementally on subsequent queries.
            with db.connection:
                db.connection.execute(
                    "DELETE FROM fact_embeddings WHERE provider=? AND length(vector)!=?",
                    (provider, unpacker.size),
                )
        return scores
