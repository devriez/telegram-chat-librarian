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

    def deliver(self):
        return alerts.deliver_pending(self.send, root=self.root, state=self.state)

    @patch.object(usage, "limit", return_value=100)
    def test_request_signals_and_delivery_race(self, _limit):
        marker = usage.LEDGER.with_name(usage.LEDGER.name + ".notify")
        with usage.request_slot("query") as request_id:
            usage.record_usage(request_id, 80)
            self.assertFalse(marker.exists())
        self.assertTrue(marker.exists())
        self.send.return_value = False
        self.assertFalse(self.deliver())
        self.assertFalse(marker.exists())
        self.assertTrue(marker.with_suffix(".pending").exists())

        def next_request(_text):
            with usage.request_slot("query") as request_id:
                usage.record_usage(request_id, 20)
            return True

        self.send.side_effect = next_request
        self.assertTrue(self.deliver())
        self.assertTrue(marker.exists())
        self.send.side_effect = None
        self.send.return_value = True
        self.assertTrue(self.deliver())
        self.assertIn("100%", self.send.call_args.args[0])
        self.assertFalse(marker.exists())
        self.assertFalse(marker.with_suffix(".pending").exists())
        with self.assertRaises(usage.BudgetError), usage.request_slot("query"):
            self.fail("Exhausted budget admitted a request")
        self.assertFalse(marker.exists())

    def test_unreported_attempt_and_signal_failure(self):
        with self.assertRaises(TimeoutError), usage.request_slot("query"):
            raise TimeoutError
        self.assertTrue(usage.LEDGER.with_name(usage.LEDGER.name + ".notify").exists())
        self.assertTrue(self.deliver())
        self.send.assert_not_called()
        with patch.object(Path, "touch", side_effect=OSError):
            with self.assertRaises(TimeoutError), usage.request_slot("query"):
                raise TimeoutError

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
