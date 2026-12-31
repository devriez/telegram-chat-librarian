"""Offline load and privacy checks for Telegram answer admission."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from src.librarian.answers import telegram_reply as bot


def question(number: int, sender: int | None = None) -> dict:
    return {
        "update_id": number,
        "message": {
            "message_id": number,
            "chat": {"id": -123, "type": "supergroup"},
            "from": {"id": sender or number},
            "text": "@bot Где музей?",
            "is_topic_message": True,
            "message_thread_id": 17,
        },
    }


class Admission(TestCase):
    def setUp(self):
        with patch.object(bot, "telegram", side_effect=[{"id": 10, "username": "bot"}, {}]):
            self.agent = bot.TelegramReplies("fake", -123, {"SUBQ_API_KEY": "fake"}.get)
        self.send = self.enterContext(patch.object(bot, "telegram"))
        self.enterContext(patch.object(bot, "typing"))
        self.enterContext(patch.object(bot.subq_usage, "question"))
        self.agent.claim = Mock(return_value=True)
        self.agent.daily = Mock()
        self.addCleanup(self.agent.answers.shutdown)
        self.addCleanup(self.agent.workers.shutdown)
        self.resume = Event()
        self.addCleanup(self.resume.set)
        self.started = [Event(), Event()]

        def slow_answer(mode, text, update_id, **kwargs):
            if update_id in (1, 2):
                self.started[update_id - 1].set()
                self.resume.wait(5)
            return "Ответ"

        self.agent.answer = Mock(side_effect=slow_answer)

    def saturate(self):
        for number in range(1, 5):
            self.agent.handle(question(number))
            if number <= 2:
                self.assertTrue(self.started[number - 1].wait(2))

    def test_slow_questions_do_not_block_polling_or_withdrawal(self):
        self.saturate()

        # The fifth question shares a conversation with the first. Its busy
        # notice waits for that reply, while the poller continues to an opt-out.
        def poll():
            self.agent.handle(question(5, sender=1))
            self.agent.handle(question(6))
            with self.agent.delivery_lock:
                self.agent.invalidate()

        with ThreadPoolExecutor(1) as poller:
            try:
                poller.submit(poll).result(timeout=2)
                self.send.assert_not_called()
            finally:
                self.resume.set()
        self.agent.workers.shutdown()
        self.send.assert_not_called()
        self.assertEqual(self.agent.answer.call_count, 2)
        self.assertEqual(self.agent.daily.start.call_count, 4)
        self.assertEqual(self.agent.daily.busy.call_count, 2)
        self.assertFalse(self.agent._tails)
        self.assertTrue(self.agent.notice_capacity.acquire(blocking=False))
        for _ in range(4):
            self.assertTrue(self.agent.capacity.acquire(blocking=False))

    def test_busy_notice_is_bounded_and_scoped_to_topic(self):
        self.saturate()
        with self.agent.delivery_lock:
            self.agent.handle(question(5))
            self.agent.handle(question(6))
            self.agent.claim.return_value = False
            self.agent.handle(question(5))
            self.assertEqual(self.agent.daily.busy.call_count, 2)
            self.assertEqual(len(self.agent._tails), 5)
            sent = self.agent._tails[(-123, 5, 17)]
        self.assertTrue(sent.wait(2))
        self.send.assert_called_once()
        _, method, payload = self.send.call_args.args
        self.assertEqual(method, "sendMessage")
        self.assertEqual(payload["reply_parameters"], {"message_id": 5})
        self.assertEqual(payload["message_thread_id"], 17)
        self.assertNotIn("музей", str(payload))
        self.resume.set()
        self.agent.workers.shutdown()
        self.assertEqual(self.agent.answer.call_count, 4)

    def test_busy_notice_respects_preview_and_invalidation(self):
        preview = self.agent.preview = Mock()
        preview.permits.return_value = False
        message = question(1)["message"]
        self.agent._notify_busy(message, "group", None, self.agent.generation)
        self.send.assert_not_called()
        preview.permits.return_value = True
        self.agent._notify_busy(message, "group", None, self.agent.generation - 1)
        self.send.assert_not_called()
        self.agent._notify_busy(message, "group", None, self.agent.generation)
        self.assertTrue(self.send.call_args.args[2]["protect_content"])
