import json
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
            with u.ledger() as db:
                self.assertEqual(u.counted(db), 19)
                self.assertEqual(
                    db.execute("SELECT sum(tokens) FROM requests").fetchone()[0], 33019
                )

    def test_timeout_and_bad_usage_do_not_charge_or_leak_inputs(self):
        for failure in (TimeoutError(), HTTPError("https://example.invalid", 500, "", {}, None)):
            with (
                patch.object(embeddings, "urlopen", side_effect=failure),
                self.assertRaises(u.EmbeddingError),
            ):
                embeddings.request_vectors(["test"], "query")
        for value in (None, -1, True, 2.5):
            with (
                patch.object(
                    embeddings,
                    "urlopen",
                    return_value=StringIO(json.dumps({"usage": {"total_tokens": value}})),
                ),
                self.assertRaises(u.BudgetError),
            ):
                embeddings.request_vectors(["test"], "query")
        with u.ledger() as db:
            self.assertEqual(u.counted(db), 0)
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM requests WHERE state='unreported' AND tokens=0 AND held IS NULL"
                ).fetchone()[0],
                6,
            )

    def test_charge_usage_even_if_vectors_invalid(self):
        with (
            patch.object(
                embeddings,
                "urlopen",
                return_value=StringIO('{"usage":{"total_tokens":13},"data":[]}'),
            ),
            self.assertRaises(u.EmbeddingError),
        ):
            embeddings.request_vectors(["test"], "document")
        with u.ledger() as db:
            self.assertEqual(u.counted(db), 13)

    def test_old_holds_do_not_block_new_calls_or_change_history(self):
        with u.ledger() as db:
            db.executemany(
                "INSERT INTO requests(state,tokens) VALUES(?,?)",
                [
                    ("unknown", 66000),
                    ("pending", 33000),
                    ("legacy_unknown", 33000),
                    ("legacy", 15),
                    ("confirmed", 10),
                ],
            )
        with u.request_slot("query") as i:
            with u.ledger() as db:
                self.assertEqual(u.counted(db), 25)
            u.record_usage(i, 13)
            with self.assertRaises(u.BudgetError):
                u.record_usage(i, 0)
        with u.ledger() as db:
            self.assertEqual(u.counted(db), 38)

    def test_last_batch_counts_in_full_and_stops_following_calls(self):
        result = {"usage": {"total_tokens": 17}, "data": [{"index": 0, "embedding": [0] * 1024}]}
        with (
            patch.dict(os.environ, VOYAGE_TOKEN_LIMIT="1"),
            patch.object(embeddings, "urlopen", return_value=StringIO(json.dumps(result))) as api,
        ):
            embeddings.request_vectors(["test"], "query")
            with self.assertRaises(u.BudgetError):
                embeddings.request_vectors(["test"], "query")
            api.assert_called_once()
        with u.ledger() as db:
            self.assertEqual(u.counted(db), 17)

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
            embeddings.request_vectors(["test"], "query")

    def test_concurrent(self):
        def attempt(_):
            try:
                with u.request_slot("query") as i:
                    u.record_usage(i, 33000)
                    return True
            except u.BudgetError:
                return False

        with ThreadPoolExecutor(5) as pool:
            self.assertEqual(sum(pool.map(attempt, range(8))), 2)

    def test_warnings_once(self):
        out = StringIO()
        with redirect_stdout(out):
            for tokens in (63000, 1):
                with u.request_slot("query") as i:
                    u.record_usage(i, tokens)
                amt = subq_usage.reserve("test", 0, 1999900)
                subq_usage.settle("test", amt, dict(prompt_tokens=0, completion_tokens=0))
        for provider in ("SubQ", "Voyage"):
            for pct in (80, 95):
                self.assertEqual(out.getvalue().count(f"{provider} ≥ {pct}%"), 1)

    def test_disabled(self):
        with patch.dict(os.environ, VOYAGE_TOKEN_LIMIT="0", SUBQ_BUDGET_USD="0"):
            with patch.object(embeddings, "urlopen") as api, self.assertRaises(u.BudgetError):
                embeddings.request_vectors(["test"], "query")
            api.assert_not_called()
            with self.assertRaises(OSError):
                subq_usage.reserve("test", 1, 1)
