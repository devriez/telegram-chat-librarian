"""Offline regression checks for local aggregate group metrics."""

import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from unittest import TestCase
from unittest.mock import Mock, patch

from src.librarian.answers import telegram_reply, universal_agent
from src.librarian.privacy.redaction import CleanText, RedactionError
from src.librarian.privacy.withdrawals import author_digest
from src.librarian.usage import daily, subq_usage


class DailyTests(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "daily.sqlite3"
        self.monitor = daily.Daily(b"x" * 32, -1224, path=self.path)
        self.addCleanup(self.monitor.writer.shutdown)

    def test_numeric_only_restarts_and_distinct_preview(self):
        monitor = self.monitor
        user = 654987123
        self.assertEqual(daily.report(self.path), [])
        with patch.object(daily, "today", return_value="2026-03-08"):
            first = monitor.start(user)
            second = monitor.start(user)
            monitor.busy()
            first.finish("deadline", 0.1, 45)
            first.abort()
            second.finish("answered", 1.3, 5)
            first.charge(subq_usage.QuestionUsage(cost=200, pending=1, retries=2))
            key = author_digest(monitor.secret, monitor.chat_id, user)
            monitor.forget(key)
            self.assertNotIn(key, monitor.authors)
            monitor.writer.shutdown()
            for preview in (True, False):
                other = daily.Daily(b"x" * 32, -1224, preview=preview, path=self.path)
                with other.writer:
                    other.start(user).finish("sensitive question text", 0, 0)
        row, preview = daily.report(self.path)
        self.assertEqual(row["sessions"], 2)
        self.assertEqual(row["senders"], 2)
        self.assertEqual(row["two_plus"], 1)
        self.assertEqual(row["peak"], 2)
        self.assertEqual(row["busy"], 1)
        self.assertEqual(row["deadline"], 1)
        self.assertEqual(row["unknown"], 1)
        self.assertEqual(row["retries"], 2)
        self.assertEqual(row["accepted"], 3)
        self.assertEqual(row["completed"], 3)
        self.assertEqual(row["total_p95_seconds_upper"], 45)
        self.assertEqual(row["queue_p50_seconds_upper"], 1)
        self.assertEqual(row["usd"], 200 / subq_usage.UNIT)
        self.assertEqual(preview["mode"], "preview")
        self.assertEqual(preview["worker"], 1)
        data = self.path.read_bytes()
        for value in (key, str(user), "sensitive question text"):
            self.assertNotIn(value.encode(), data)

    def test_admission_day_and_late_charge(self):
        with patch.object(daily, "today", return_value="2026-03-09"):
            before = self.monitor.start(10)
        with patch.object(daily, "today", return_value="2026-03-10"):
            self.monitor.start(10).abort()
            before.finish("suppressed", 0, 2)
            before.charge(subq_usage.QuestionUsage(cost=123))
        self.monitor.writer.shutdown()
        before, after = daily.report(self.path)
        self.assertEqual(before["usd"], 123 / subq_usage.UNIT)
        self.assertEqual(after["usd"], 0)
        self.assertEqual(before["suppressed"], 1)
        self.assertEqual(after["senders"], 1)
        self.assertNotIn("two_plus", after)
        self.assertEqual(self.monitor.active, 0)

    def test_unavailable_storage_does_not_block_answers(self):
        self.monitor.path = self.path / "missing-dir" / "daily.sqlite3"
        with patch("builtins.print") as output:
            self.monitor.start(111111).finish("missing", 0.1, 1)
            self.monitor.writer.shutdown()
        output.assert_called_with("Daily statistics unavailable.", flush=True)
        self.assertEqual(self.monitor.active, 0)
        self.assertEqual(daily.report(self.monitor.path), [])

    def test_group_answer_reasons_and_delivery(self):
        agent = object.__new__(universal_agent.UniversalAgent)
        agent.private_enabled = agent.knowledge_enabled = False
        agent.chat_id, agent.username, agent.public_username = -1224, "bot", ""
        agent.generation = 1
        agent.token = "fake"
        agent.delivery_lock = Lock()
        agent.answers = self.enterContext(ThreadPoolExecutor(max_workers=1))
        agent.memory = Mock()
        agent.memory.for_message.side_effect = lambda *a: universal_agent.Turn()
        self.enterContext(patch.object(subq_usage, "question"))
        telegram = self.enterContext(patch.object(telegram_reply, "telegram"))
        clean = self.enterContext(
            patch.object(universal_agent, "clean", return_value=CleanText("тест", "тест"))
        )
        ask = self.enterContext(patch.object(agent, "ask_subq"))
        update = dict(
            update_id=22, message={"chat": {"id": -1224}, "from": {"id": 20}, "message_id": 21}
        )

        def send():
            agent.deliver(update, "group", "тест", time.monotonic(), metric=self.monitor.start(20))

        with patch.object(agent, "group_answer", return_value=universal_agent.MASKED_REPLY):
            send()
        ask.side_effect = TimeoutError()
        send()
        ask.side_effect = None
        ask.return_value = ({"action": "invalid"}, 0)
        send()
        clean.side_effect = RedactionError()
        send()
        telegram.side_effect = OSError()
        send()
        self.monitor.writer.shutdown()
        (row,) = daily.report(self.path)
        self.assertEqual(row["delivery"], 1)
        self.assertEqual(row["masking"], 2)
        self.assertEqual(row["timeout"], 1)
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["retries"], 4)
