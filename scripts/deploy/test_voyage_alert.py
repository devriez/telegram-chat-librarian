"""Private delivery and local accounting checks with isolated ledgers."""

import sqlite3
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import voyage_alert as alerts

from src.librarian.usage import embedding_usage as usage


class VoyageAlerts(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = self.root / ".env.vps"
        self.env.write_text("VPS_VOYAGE_TOKEN_LIMIT=100\n")
        self.state = self.root / "alert.json"
        self.send = Mock(return_value=True)
        self.enterContext(
            patch.object(usage, "LEDGER", self.root / ".vps-data/.voyage-usage.sqlite3")
        )

    def add(self, tokens, state="confirmed"):
        with usage.ledger() as db:
            db.execute("INSERT INTO requests(tokens,state) VALUES (?,?)", (tokens, state))

    def check(self):
        return alerts.check(self.send, root=self.root, state=self.state)

    def test_thresholds_are_based_on_charges_once_per_cap(self):
        self.add(10000, "unknown")
        self.add(10000, "legacy_unknown")
        self.add(79, "legacy")
        self.assertTrue(self.check())
        self.send.assert_not_called()
        for delta, threshold in ((1, 80), (15, 95), (7, 100)):
            self.add(delta)
            self.assertTrue(self.check())
            self.assertIn(f"{threshold}%", self.send.call_args.args[0])
            self.assertTrue(self.check())
        self.assertEqual(self.send.call_count, 3)
        self.assertIn("Осталось 0", self.send.call_args.args[0])
        self.env.write_text('VPS_VOYAGE_TOKEN_LIMIT="125" # new cap\n')
        self.assertTrue(self.check())
        self.assertEqual(self.send.call_count, 4)

    def test_failed_delivery_retried_and_thresholds_combined(self):
        self.add(97)
        self.send.side_effect = [False, True]
        self.assertFalse(self.check())
        self.assertFalse(self.state.exists())
        self.assertTrue(self.check())
        self.assertTrue(self.check())
        self.assertEqual(self.send.call_count, 2)
        self.assertIn("95%", self.send.call_args.args[0])

    def test_missing_ledger_and_disabled_or_invalid_cap(self):
        with self.assertRaises(sqlite3.OperationalError):
            self.check()
        self.add(123)
        self.env.write_text("VPS_VOYAGE_TOKEN_LIMIT=0\n")
        self.assertTrue(self.check())
        self.env.write_text("VPS_VOYAGE_TOKEN_LIMIT=wrong\n")
        with self.assertRaises(ValueError):
            self.check()
        self.send.assert_not_called()
        with sqlite3.connect(usage.LEDGER) as db:
            self.assertEqual(usage.counted(db), 123)
