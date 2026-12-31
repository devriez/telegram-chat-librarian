"""Offline checks for owner-only archive evidence."""

import unittest
from unittest.mock import patch

from src.librarian.retrieval import archive_d, semantic_search


class ArchiveDTests(unittest.TestCase):
    def test_outbound_amounts(self):
        body = "12500 евро, 12 500 EUR, 59000€, 3 месяца, если есть договор. [PII]"
        self.assertEqual(archive_d.excerpt(body), body)
        self.assertEqual(
            archive_d.excerpt("123456789 евро @example https://example.invalid/12345 12345"),
            "[PII] евро [PII] [PII] [PII]",
        )

    def test_skip_only_empty_suggestions(self):
        for text in ("Вот ещё можно: [PII]", "И ещё: https://example.invalid", "[PII] [PII]"):
            self.assertEqual(archive_d.excerpt(text), "")
        self.assertEqual(archive_d.excerpt("В музее: [PII]"), "В музее: [PII]")

    def test_lookup_policy(self):
        self.assertEqual(archive_d.prefixes("Кто платил за билеты и билет?"), ["биле", "плат"])
        with (
            patch.object(semantic_search.glossary, "normalize", side_effect=lambda c, q, p: q),
            patch.object(semantic_search.minilm, "encode", return_value=[[1.0]]) as encode,
            patch.object(semantic_search, "psql", return_value="[]") as db,
        ):

            def query(preview):
                semantic_search.search(
                    -100123,
                    "Сколько стоит билет?",
                    "2026-01-01T00:00Z",
                    "2026-02-01T00:00Z",
                    archive_preview=preview,
                )
                sql = db.call_args.args[0]
                for clause in (
                    "m.chat_id = -100123",
                    "s.search_enabled",
                    "m.sent_at >= p.since_at",
                    "m.sent_at < p.until_at",
                    "e.text_hash",
                ):
                    self.assertIn(clause, sql)
                return sql

            self.assertNotIn("probable AS", query(False))
            ranked = query(True)
            for clause in (
                "probable AS",
                "m.topic_id IS NOT DISTINCT FROM a.topic_id",
                "interval '8 minutes'",
                "LIMIT 40",
            ):
                self.assertIn(clause, ranked)
            encode.side_effect = semantic_search.minilm.ModelError
            fallback = query(True)
            self.assertIn("search_messages(", fallback)
            self.assertNotIn("probable AS", fallback)
