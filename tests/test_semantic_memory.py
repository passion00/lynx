from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from lynx_core.database import LynxDatabase
from lynx_core.memory_retriever import ranked_memories
from lynx_core.semantic_memory import BATCH_SIZE, LocalEmbeddings, validate_endpoint
from lynx_core.settings import LynxSettings, load_settings, save_settings


def response_for(vectors):
    response = Mock(status_code=200)
    payload = {
        "data": [{"index": i, "embedding": v} for i, v in reversed(list(enumerate(vectors)))]
    }
    response.iter_content.return_value = [json.dumps(payload).encode()]
    return response


class SemanticTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.db = LynxDatabase(self.path / "test.db")
        self.addCleanup(self.db.close)
        self.settings = LynxSettings(semantic_enabled=True)
        self.post = Mock()
        self.backend = LocalEmbeddings(self.settings, request_post=self.post)

    def test_default_off_and_endpoint_restricted_to_loopback(self):
        self.db.save_fact("I like hiking.")
        self.assertFalse(LynxSettings().semantic_enabled)
        for url in (
            "http://example.org:80",
            "http://127.0.0.1@localhost:8082",
            "http://localhost.evil:8082",
            "http://127.0.0.1:8082?secret=1",
            "file:///memory",
            "https://localhost:bad",
        ):
            self.settings.embedding_endpoint = url
            self.assertEqual(self.backend.scores(self.db, "trekking"), {})
        self.post.assert_not_called()
        for url in (
            "http://[::1]:4001",
            "http://127.0.0.1:8000/embed",
            "http://localhost:80",
        ):
            validate_endpoint(url)

    def test_hybrid_result_cache_and_incremental_invalidation(self):
        first = self.db.save_fact("I enjoy hiking.")
        second = self.db.save_fact("I enjoy coffee.")
        self.post.return_value = response_for([[1, 0], [0, 1], [1, 0]])
        hits = ranked_memories(self.db, "trekking", semantic=self.backend)
        self.assertEqual([hit.id for hit in hits], [first])
        self.assertFalse(self.post.call_args.kwargs["allow_redirects"])
        self.assertEqual(len(self.post.call_args.kwargs["json"]["input"]), 3)
        self.post.return_value = response_for([[1, 0]])
        self.assertEqual(set(self.backend.scores(self.db, "walking")), {first})
        self.assertEqual(self.post.call_args.kwargs["json"]["input"], ["walking"])
        self.db.edit_fact(second, "I enjoy walking.")
        self.post.return_value = response_for([[1, 0], [1, 0]])
        self.assertEqual(set(self.backend.scores(self.db, "walking")), {first, second})
        self.assertEqual(
            self.post.call_args.kwargs["json"]["input"], ["walking", "I enjoy walking."]
        )
        self.db.set_fact_active(first, False)
        self.db.forget_fact(second)
        self.assertFalse(
            self.db.connection.execute("SELECT * FROM fact_embeddings").fetchall()
        )

    def test_wrong_entity_rejected_despite_high_similarity(self):
        cat = self.db.save_fact("My cat's name is Luna.")
        self.db.save_fact("My father's name is Alex.")
        self.post.return_value = response_for([[1, 0], [1, 0], [0, 1]])
        hits = ranked_memories(self.db, "cat name", semantic=self.backend)
        self.assertEqual([hit.id for hit in hits], [cat])

    def test_malformed_or_unavailable_service_preserves_lexical_recall(self):
        key = self.db.save_fact("I collect stamps.")
        for failure in (
            requests.Timeout("timeout"),
            response_for([[0], [0]]),
            response_for([[float("nan")], [1]]),
            response_for([[1]]),
            response_for([[1], [1, 0]]),
            Mock(status_code=302),
        ):
            self.post.side_effect = [failure]
            hits = ranked_memories(self.db, "stamps", semantic=self.backend)
            self.assertEqual([hit.id for hit in hits], [key])
        self.assertEqual(
            self.db.connection.execute("SELECT count(*) FROM fact_embeddings").fetchone()[0],
            0,
        )

    def test_batch_bound_and_change_of_model(self):
        for n in range(BATCH_SIZE + 2):
            self.db.save_fact(f"I buy tea variety {n}.")
        self.post.return_value = response_for([[1]] * (BATCH_SIZE + 1))
        self.backend.scores(self.db, "tea")
        self.assertEqual(len(self.post.call_args.kwargs["json"]["input"]), BATCH_SIZE + 1)
        self.post.return_value = response_for([[1]] * 3)
        self.backend.scores(self.db, "tea")
        self.assertEqual(len(self.post.call_args.kwargs["json"]["input"]), 3)
        self.settings.embedding_model = "different"
        self.backend.scores(self.db, "tea")
        self.assertEqual(len(self.post.call_args.kwargs["json"]["input"]), BATCH_SIZE + 1)

    def test_edit_during_embedding_never_reinserts_old_vector(self):
        key = self.db.save_fact("I like apples.")

        def edit(*args, **kwargs):
            self.db.edit_fact(key, "I like pears.")
            return response_for([[1], [1]])

        self.post.side_effect = edit
        self.assertFalse(self.backend.scores(self.db, "apples"))
        self.assertFalse(
            self.db.connection.execute("SELECT * FROM fact_embeddings").fetchall()
        )

    def test_dimension_change_at_same_endpoint_rebuilds_wrong_width_vectors(self):
        key = self.db.save_fact("I enjoy hiking.")
        self.post.side_effect = [
            response_for([[1, 0], [1, 0]]),
            response_for([[1, 0, 0]]),
            response_for([[1, 0, 0], [1, 0, 0]]),
        ]
        self.assertEqual(self.backend.scores(self.db, "trekking"), {key: 1.0})
        self.assertEqual(self.backend.scores(self.db, "trekking"), {})
        self.assertEqual(self.backend.scores(self.db, "trekking"), {key: 1.0})
        self.assertEqual(len(self.post.call_args.kwargs["json"]["input"]), 2)

    def test_oversized_embedding_response_is_closed_and_lexical_search_still_works(self):
        key = self.db.save_fact("I grow basil.")
        response = response_for([[1], [1]])
        self.post.return_value = response
        with patch("lynx_core.semantic_memory.MAX_RESPONSE_BYTES", 10):
            self.assertEqual(
                ranked_memories(self.db, "basil", semantic=self.backend)[0].id, key
            )
        response.close.assert_called_once()
        self.assertFalse(
            self.db.connection.execute("SELECT * FROM fact_embeddings").fetchall()
        )

    def test_normalization_and_preserving_unknown_settings(self):
        path = self.path / "settings.json"
        original = '{"other":42, "memory_top_k":100, "semantic_enabled":"false"}'
        path.write_text(original)
        previous = load_settings(path)
        self.assertFalse(previous.semantic_enabled)
        self.assertEqual(previous.memory_top_k, 20)
        self.assertEqual(path.read_text(), original)
        save_settings(self.settings, path)
        self.assertEqual(json.loads(path.read_text())["other"], 42)
        self.assertEqual(load_settings(path), self.settings)
        path.write_text("{bad")
        self.assertEqual(load_settings(path), LynxSettings())
        with self.assertRaises(ValueError):
            save_settings(self.settings, path)
        self.assertEqual(path.read_text(), "{bad")
