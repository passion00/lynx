"""Exercise ranked recall and sidebar search offline, using only synthetic data."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter


def measure[T](scenario: str, call: Callable[[], T]) -> T:
    """Report nine measurements without printing query contents or text results."""
    durations = []
    for _ in range(9):
        start = perf_counter()
        result = call()
        durations.append(1000 * (perf_counter() - start))
    print(
        json.dumps(
            {
                "case": scenario,
                "median_ms": round(median(durations), 3),
                "max_ms": round(max(durations), 3),
            }
        ),
        flush=True,
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    sys.path.insert(0, str(args.source.resolve()))

    from lynx_core.database import LynxDatabase
    from lynx_core.memory_retriever import ranked_memories

    with (
        TemporaryDirectory() as folder,
        closing(LynxDatabase(Path(folder) / "test.db")) as db,
    ):
        original = db.start_conversation("Cat")
        source = db.save_message(original, "user", "My cat is named Luna.")
        db.save_fact("The user's cat is named Luna.", "family", original, source)
        db.save_fact("My father's name is Alex.", "family")
        for i in range(2000):
            db.save_fact(
                f"I keep notebook {i} for project Climbing{i} and list access hours.",
                "project",
            )
        for index in range(500):
            chat = db.start_conversation(f"Field record {index}")
            for pair in range(5):
                number = 5 * index + pair
                db.save_message(
                    chat,
                    "user",
                    "I explored the hills near an old school this afternoon and marked "
                    f"section {number} of the foothills trail on a printed map. "
                    "The hiking group is planning another visit in the summer.",
                )
                db.save_message(
                    chat,
                    "assistant",
                    f"Record {number}. The map can help us plan the route and "
                    "share it with a hiking partner.",
                )
        print(
            json.dumps(
                {
                    "facts": 2002,
                    "messages": 5001,
                    "conversations": 501,
                    "fts5": db.fts_enabled,
                }
            )
        )

        def recall(query: str):
            return ranked_memories(db, query, message_limit=500)

        hits = measure("indexed_cat", lambda: recall("Kedimin adı ne?"))
        assert len(hits) == 1 and hits[0].message_id == source
        projects = measure("broad_projects", lambda: recall("My projects"))
        unrelated = measure("unrelated", lambda: recall("How do eclipses work?"))
        old = measure("historical", lambda: recall("Foothills trail"))
        single = measure("specific_search", lambda: db.search_conversations("section 1947"))
        many = measure("broad_search", lambda: db.search_conversations("printed map"))
        assert len(projects) == 4 and not unrelated and old
        assert len(single) == 1 and len(many) == 100

        names = iter(["Nova", "Luna"] * 5)
        winner = measure(
            "correction",
            lambda: db.save_fact(f"My cat is named {next(names)}.", "family"),
        )
        hits = recall("What is my cat called?")
        assert len(hits) == 1 and hits[0].id == winner and "Nova" in hits[0].text


if __name__ == "__main__":
    main()
