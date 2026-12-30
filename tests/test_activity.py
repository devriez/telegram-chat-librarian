"""Private operator alerts without Telegram or paid calls."""

import io
import socket
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from scripts.deploy import activity_alert
from src.librarian.answers import telegram_reply as bot
from src.librarian.usage import activity, subq_usage


class ActivityTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "activity.sqlite3"
        self.send = Mock()
        self.restart()

    def restart(self):
        if hasattr(self, "monitor"):
            self.monitor.worker.shutdown()
        self.monitor = activity.Activity(self.path, b"a" * 32, -123, self.send)
        self.addCleanup(self.monitor.worker.shutdown)

    def questions(self, n, user=71, now=1000):
        with patch.object(activity.time, "time", return_value=now):
            for _ in range(n):
                ticket = self.monitor.start(user)
                self.monitor.finish(ticket, subq_usage.QuestionUsage(111, 500))
            self.monitor.worker.submit(lambda: None).result()
        return ticket

    def test_socket_requires_confirmation_and_suppresses_echo(self):
        path = self.path.with_name("activity.sock")

        def serve():
            conn, _ = server.accept()
            with conn, conn.makefile("rb") as stream:
                ok = activity_alert.deliver(stream, sender)
                conn.sendall(b"OK\n" if ok else b"ERROR\n")

        def emit(text):
            print(text)
            return sender.call_count > 1

        sender = Mock(side_effect=emit)
        output = io.StringIO()
        with (
            socket.socket(socket.AF_UNIX) as server,
            ThreadPoolExecutor(1) as pool,
            redirect_stdout(output),
        ):
            server.settimeout(3)
            server.bind(str(path))
            server.listen()
            self.monitor.send = lambda user, rows: activity.notify(path, user, rows)
            first = pool.submit(serve)
            self.questions(10)
            first.result()
            second = pool.submit(serve)
            self.questions(2)
            second.result()
        self.assertEqual(sender.call_count, 2)
        self.assertIn("Telegram ID 71", sender.call_args.args[0])
        self.assertNotIn("71", output.getvalue())

    def test_delivery_probe_is_distinct_from_real_alerts(self):
        message = activity_alert.render([0, [[600, 10, 0, 0, 0]]])
        self.assertIn("Тест", message)
        self.assertNotIn("Telegram ID", message)

    def test_host_rejects_text_extra_recipient_and_invalid_counters(self):
        for data in (
            b"{}",
            b"[-1,[]]",
            b'[1,["text"]]',
            b"[1,[[600,10,-1,0,0]]]",
            b"[1,[[600,10,1,1,0]],42]",
            b"x" * 512,
        ):
            self.assertFalse(activity_alert.deliver(io.BytesIO(data + b"\n"), self.send))
        self.send.assert_not_called()

    def test_thresholds_isolation_restart_and_expiry(self):
        self.questions(9)
        self.questions(9, user=72)
        self.send.assert_not_called()
        self.restart()
        self.questions(92)
        self.assertEqual(self.send.call_count, 3)
        for call, count in zip(self.send.call_args_list, (10, 30, 100), strict=True):
            text = activity_alert.render(call.args)
            self.assertIn("Telegram ID 71", text)
            self.assertIn(f"{count} запросов", text)
            self.assertIn(f"{count * 111} токенов", text)
            self.assertIn(f"${count * 500 / 100_000_000:.6f}", text)
        self.questions(9, now=1600)
        self.assertEqual(self.send.call_count, 3)
        self.questions(1, now=1600)
        self.assertEqual(self.send.call_count, 4)
        self.questions(19, now=87400)
        self.assertEqual(self.send.call_count, 5)
        self.questions(1, now=87400)
        self.assertEqual(self.send.call_count, 6)

    def test_failed_delivery_retries_without_logging_sensitive_data(self):
        self.send.side_effect = [OSError("private"), None]
        with patch("builtins.print") as log:
            self.questions(12)
        self.assertNotIn("private", str(log.call_args_list))
        self.assertEqual(self.send.call_count, 2)
        self.assertIn("11 запросов", activity_alert.render(self.send.call_args.args))

    def test_storage_failure_is_advisory(self):
        self.monitor.path = self.path.parent
        with patch("builtins.print") as log:
            self.questions(1)
        self.assertTrue(log.called)
        self.send.assert_not_called()

    def test_withdrawal_and_late_completion(self):
        self.questions(9, now=time.time())
        pending = self.monitor.start(71)
        self.monitor.forget(pending.key)
        self.monitor.finish(pending, subq_usage.QuestionUsage())
        self.questions(9, now=time.time())
        self.send.assert_not_called()
        activity.cleanup(self.path, {pending.key: int(time.time())})
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM activity").fetchone()[0], 0)

    def test_parallel_replies_count_claimed_questions_only(self):
        agent = object.__new__(bot.TelegramReplies)
        agent.activity = self.monitor
        agent.token, agent.chat_id, agent.username = "fake", -123, "bot"
        agent.public_username, agent.group_url, agent.private_enabled = "", None, True
        agent.capacity = bot.BoundedSemaphore(4)
        agent._tail_lock, agent._tails = bot.Lock(), {}
        self.questions(9, now=time.time())

        def answer(mode, question, update_id, **kwargs):
            for _ in range(2):
                amount = subq_usage.reserve("bot", 100, 100)
                subq_usage.settle(
                    "bot",
                    amount,
                    dict(
                        prompt_tokens=20,
                        completion_tokens=5,
                        prompt_tokens_details={"cached_tokens": 10},
                    ),
                )
            if update_id == 1:
                subq_usage.reserve("bot", 100, 100)
            return "Ответ"

        with (
            patch.object(subq_usage, "LEDGER", self.path.with_name("usage.sqlite3")),
            patch.object(subq_usage, "limit", return_value=10**8),
            patch.object(agent, "claim", side_effect=lambda u: u["update_id"] != 3),
            patch.object(agent, "answer", side_effect=answer) as replies,
            patch.object(bot, "typing"),
            patch.object(bot, "telegram"),
            ThreadPoolExecutor(2) as agent.answers,
            ThreadPoolExecutor(4) as agent.workers,
        ):
            for i, text in enumerate(
                ("@bot вопрос", "@bot вопрос", "@bot повтор", "/ping", "обычный текст"), 1
            ):
                private = i == 4
                msg = dict(
                    chat=dict(id=71 if private else -123, type="private" if private else "group"),
                    message_id=i,
                    text=text,
                )
                msg["from"] = {"id": 72 if i == 2 else 71}
                agent.handle(dict(update_id=i, message=msg))
        self.monitor.worker.shutdown()
        self.assertEqual(replies.call_count, 3)
        self.send.assert_called_once()
        alert = activity_alert.render(self.send.call_args.args)
        self.assertIn("1049 токенов", alert)
        self.assertIn("$0.000052", alert)
        self.assertIn("Неполные", alert)
        self.assertNotIn("вопрос", alert)
