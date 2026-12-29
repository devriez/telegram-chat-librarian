"""Public topic index tests. All queries and vectors are synthetic."""

import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

from src.librarian import knowledge
from src.librarian.knowledge import index_topics, routing
from src.librarian.knowledge.topics import TOPICS
from src.librarian.usage.embedding_usage import EmbeddingError

VECTOR = [1.0] + [0.0] * 1023


class TopicIndexTests(TestCase):
    def test_initial_sync_and_reuse(self):
        db = MagicMock()
        db.execute.side_effect = [[], TOPICS.items()]
        with patch.object(
            index_topics,
            "request_vectors",
            side_effect=lambda batch, *a, **kw: [VECTOR] * len(batch),
        ) as api:
            self.assertEqual(index_topics.sync_topics(db), 82)
            self.assertEqual(index_topics.sync_topics(db), 0)
        self.assertEqual([len(c.args[0]) for c in api.call_args_list], [32, 32, 18])
        self.assertEqual([s for c in api.call_args_list for s in c.args[0]], list(TOPICS.values()))
        for c in api.call_args_list:
            self.assertEqual(c.args[1], "query")
            self.assertEqual(c.kwargs["model"], knowledge.MODEL)
        db.transaction.assert_called_once()

    def test_changed_phrase_only(self):
        db = MagicMock()
        db.execute.return_value = (TOPICS | {8: "previous"}).items()
        with patch.object(index_topics, "request_vectors", return_value=[VECTOR]) as api:
            self.assertEqual(index_topics.sync_topics(db), 1)
            api.assert_called_once_with([TOPICS[8]], "query", model=knowledge.MODEL)

    def test_failed_batch_never_writes_partial_index(self):
        db = MagicMock()
        db.execute.return_value = []
        with patch.object(
            index_topics, "request_vectors", side_effect=[[VECTOR] * 32, EmbeddingError("offline")]
        ):
            with self.assertRaises(EmbeddingError):
                index_topics.sync_topics(db)
        db.transaction.assert_not_called()

    def test_stale_missing_or_invalid_never_use_network(self):
        with (
            patch.object(knowledge, "psql") as sql,
            patch("src.librarian.embeddings.embeddings.urlopen", side_effect=AssertionError),
        ):
            self.assertIsNone(routing.lookup([999]))
            sql.assert_not_called()
            for data in ([], [[8, "wrong", VECTOR]], [[8, TOPICS[8], VECTOR]]):
                sql.return_value = json.dumps(data)
                self.assertIsNone(routing.lookup([8, 60]))
                self.assertIn(knowledge.MODEL, sql.call_args.args[0])

    def test_separate_rankings_and_shared_document(self):
        def doc(code, body):
            title, url = knowledge.SOURCES[code]
            return dict(code=code, body=body, title=title, url=url, checked_at="2026-12-29")

        first = [[doc("bmf", "a"), doc("bmf", "b")]] + [
            [doc(code, "other")] for code in list(knowledge.LAWS)[:5]
        ]
        second = [[doc("elster", "form")], [doc("bmf", "c")]]
        third = [[doc("drv", "guide")]]
        ids = [60, 56, 68]
        data = json.dumps([[i, TOPICS[i], [i]] for i in reversed(ids)])
        with (
            patch.object(knowledge, "psql", return_value=data),
            patch.object(knowledge, "rank", side_effect=[first, second, third]) as rank,
            patch("src.librarian.embeddings.embeddings.urlopen", side_effect=AssertionError),
        ):
            rows = knowledge.search_knowledge(ids)
        self.assertEqual([c.args[0] for c in rank.call_args_list], [[i] for i in ids])
        self.assertEqual([c.kwargs["topics"] for c in rank.call_args_list], [[i] for i in ids])
        self.assertEqual([r["code"] for r in rows[:3]], ["bmf", "elster", "drv"])
        self.assertEqual(rows[0]["body"], "a\nc")
        self.assertEqual(len({r["code"] for r in rows}), 5)
