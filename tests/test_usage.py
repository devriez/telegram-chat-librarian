import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from src.librarian.embeddings import embeddings
from src.librarian.usage import embedding_usage as u
from src.librarian.usage import subq_usage


class Usage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for obj in (u, subq_usage):
            p = patch.object(obj, "LEDGER", Path(tmp.name) / obj.LEDGER.name)
            p.start()
            self.addCleanup(p.stop)
        env = patch.dict(
            os.environ,
            VOYAGE_RPM="60",
            VOYAGE_TOKEN_LIMIT="66000",
            VOYAGE_API_KEY="dummy",
            SUBQ_BUDGET_USD="1",
        )
        env.start()
        self.addCleanup(env.stop)

    def test_legacy_repeated_report(self):
        with closing(sqlite3.connect(u.LEDGER)) as db, db:
            db.execute("CREATE TABLE requests(tokens INTEGER NOT NULL)")
            db.executemany("INSERT INTO requests VALUES (?)", [(33000,), (19,), (0,)])
        for _ in range(2):
            out = StringIO()
            with redirect_stdout(out):
                u.report(25)
            self.assertIn("+6", out.getvalue())
            self.assertIn("33,000", out.getvalue())
            with u.ledger() as db:
                self.assertEqual(u.counted(db), 33019)
            with self.assertRaises(u.BudgetError):
                u.reserve(1)

    def test_timeout_keeps_reservation(self):
        with (
            patch.object(embeddings, "urlopen", side_effect=TimeoutError()),
            self.assertRaises(u.EmbeddingError),
        ):
            embeddings.request_vectors(["test"], "query")
        with u.ledger() as db:
            self.assertEqual(
                db.execute("SELECT state,tokens FROM requests").fetchone(), ("unknown", 33000)
            )

    def test_stale_and_late(self):
        i = u.reserve(1)
        with u.ledger() as db:
            db.execute("UPDATE requests SET created_at=1")
        with u.ledger() as db:
            self.assertEqual(db.execute("SELECT state FROM requests").fetchone()[0], "unknown")
        u.record_usage(i, 13)
        with self.assertRaises(u.BudgetError):
            u.record_usage(i, 0)
        with u.ledger() as db:
            self.assertEqual(u.counted(db), 13)

    def test_429(self):
        failure = HTTPError("https://example.invalid", 429, "", {"Retry-After": "15"}, None)
        with (
            patch.object(embeddings, "urlopen", side_effect=failure),
            self.assertRaises(u.RateLimited),
        ):
            embeddings.request_vectors(["test"], "query")
        with u.ledger() as db:
            self.assertEqual(u.counted(db), 0)
        with self.assertRaises(u.RateLimited):
            u.reserve(1)

    def test_concurrent(self):
        def attempt(_):
            try:
                return bool(u.reserve(1))
            except u.BudgetError:
                return False

        with ThreadPoolExecutor(5) as pool:
            self.assertEqual(sum(pool.map(attempt, range(8))), 2)

    def test_warnings_once(self):
        out = StringIO()
        with redirect_stdout(out):
            for _ in range(2):
                i = u.reserve(2)
                u.record_usage(i, 0)
                amt = subq_usage.reserve("test", 0, 1999900)
                subq_usage.settle("test", amt, dict(prompt_tokens=0, completion_tokens=0))
        for provider in ("SubQ", "Voyage"):
            for pct in (80, 95):
                self.assertEqual(out.getvalue().count(f"{provider} ≥ {pct}%"), 1)

    def test_disabled(self):
        with patch.dict(os.environ, VOYAGE_TOKEN_LIMIT="0", SUBQ_BUDGET_USD="0"):
            with self.assertRaises(u.BudgetError):
                u.reserve(1)
            with self.assertRaises(OSError):
                subq_usage.reserve("test", 1, 1)
