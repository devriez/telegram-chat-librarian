"""Offline regression tests for dialogue isolation and source checks."""

import time
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import patch

from src.librarian.answers import telegram_reply as bot
from src.librarian.answers.evidence import matching_thread, verify
from src.librarian.answers.reply_protocol import IncompleteAnswer
from src.librarian.dialogue.dialogue import TTL, DialogueMemory, conversation_key
from src.librarian.privacy.redaction import CleanText


def message(chat=-1, user=7, thread=3):
    return {
        "chat": {"id": chat},
        "from": {"id": user},
        "message_thread_id": thread,
        "message_id": 42,
    }


class DialogueTests(TestCase):
    def setUp(self):
        timer = patch("src.librarian.dialogue.dialogue.Timer")
        timer.start()
        self.addCleanup(timer.stop)
        self.memory = DialogueMemory()
        self.key = conversation_key(message())

    def save(self, q):
        turn = self.memory.begin(self.key)
        turn.resolve(q)
        turn.remember(q, "Ответ.")
        self.memory.commit(self.key, turn)

    def test_isolation_and_expiry(self):
        with patch("src.librarian.dialogue.dialogue.time.monotonic", return_value=1) as now:
            self.save("Где клуб «Парус»?")
            for msg in (message(user=8), message(chat=7), message(thread=9)):
                self.assertFalse(self.memory.begin(conversation_key(msg)).previous)
            self.assertIn("Парус", self.memory.begin(self.key).resolve("А сколько стоит вход?"))
            now.return_value += TTL
            self.assertFalse(self.memory.begin(self.key).previous)
            self.memory._expire()
            self.assertFalse(self.memory._data)

    def test_topic_and_window(self):
        self.save("Где мастерская?")
        self.save("Когда там открыто?")
        self.save("А по выходным?")
        turn = self.memory.begin(self.key)
        self.assertEqual(len(turn.previous), 3)
        self.assertIn("мастерская", turn.resolve("А сколько стоит?"))
        for q in ["А когда клуб «Парус»?", "Во сколько начинается ярмарка?"]:
            turn = self.memory.begin(self.key)
            self.assertEqual(turn.resolve(q), q)
            self.assertFalse(turn.previous)

    def test_title_fallback_without_unrelated_evidence(self):
        agent = object.__new__(bot.TelegramReplies)
        agent._select_sources = lambda *_: dict(chat=True, topics=[])
        agent.chat_id, agent.username, agent.public_username = -100123, "bot", ""
        with (
            patch.object(bot, "clean", side_effect=lambda s: CleanText(s, s)),
            patch.object(
                bot,
                "search",
                side_effect=[
                    [dict(message_id=22, body="Клуб «Сосна», вход 10 евро.")],
                    [dict(message_id=30, body="Клуб «Дуб», вход 7 евро.")],
                ],
            ) as search,
            patch.object(
                agent, "ask_subq", return_value=(dict(found=True, summary="7 евро.", ids=[1]), 1)
            ) as ask,
        ):
            result = agent.answer("group", "Сколько стоит вход в клуб «Дуб»?")
            self.assertEqual(search.call_args.args[1], "Дуб")
            self.assertNotIn("Сосна", str(ask.call_args))
            self.assertIn('/30"', result)

    def test_commit_after_delivery(self):
        agent = object.__new__(bot.TelegramReplies)
        agent._select_sources = lambda *_: dict(chat=True, topics=[])
        agent.memory = self.memory
        agent.chat_id = -1
        agent.username = "bot"
        agent.public_username = ""
        agent.group_url = None
        agent.private_enabled = False
        agent.token = "fake"
        update = {"message": message(), "update_id": 4}
        with (
            ThreadPoolExecutor(1) as agent.answers,
            patch.object(
                bot, "clean", side_effect=lambda s: CleanText(s.replace("secret", "[PII]"), "клуб")
            ),
            patch.object(
                bot,
                "search",
                return_value=[
                    dict(message_id=7, body="Клуб «Парус» в кафе. Вход 5 евро."),
                    dict(message_id=8, body="Клуб «Маяк» в музее."),
                ],
            ) as search,
            patch.object(
                agent, "ask_subq", return_value=(dict(found=True, summary="В кафе.", ids=[1]), 5)
            ) as ask,
            patch.object(bot.subq_usage, "question"),
            patch.object(bot, "telegram", side_effect=[OSError(), True, True]),
        ):
            for i in range(2):
                agent.deliver(update, "group", "Где клуб «Парус»? secret", time.monotonic())
                self.assertEqual(len(self.memory.begin(self.key).previous), i)
            agent.deliver(update, "group", "А сколько стоит вход?", time.monotonic())
            context = ask.call_args.args[1]
            self.assertEqual(search.call_args.args[1], "Парус")
            self.assertIn("Парус", context["question"])
            self.assertNotIn("secret", str(context))
            self.assertNotIn("Маяк", str(context))
            self.assertEqual(context["dialogue"][0]["answer"], "В кафе.")

    def test_delivery_order_and_parallel_users(self):
        agent = object.__new__(bot.TelegramReplies)
        agent.chat_id, agent.username, agent.token = -1, "bot", "fake"
        agent.public_username, agent.group_url, agent.private_enabled = "", None, True
        agent.capacity = bot.BoundedSemaphore(4)
        agent._tail_lock, agent._tails = bot.Lock(), {}
        agent.memory = self.memory
        first, other, resume = bot.Event(), bot.Event(), bot.Event()
        observed = []

        def answer(mode, question, update_id, *, deadline, turn):
            if update_id == 1:
                first.set()
                resume.wait(3)
            elif update_id == 2:
                observed.append(turn.resolve(question))
            else:
                other.set()
            turn.remember(question, "Ответ")
            return "Ответ"

        with (
            patch.object(agent, "claim", return_value=True),
            patch.object(agent, "answer", side_effect=answer),
            patch.object(bot, "typing"),
            patch.object(bot, "telegram"),
            patch.object(bot.subq_usage, "question"),
            ThreadPoolExecutor(2) as agent.answers,
            ThreadPoolExecutor(3) as agent.workers,
        ):
            for i, question in enumerate(["Где клуб «Парус»?", "А вход?", "Где музей?"], 1):
                msg = message(user=8 if i == 3 else 7)
                msg["chat"]["type"] = "supergroup"
                msg["text"] = "@bot " + question
                agent.handle({"message": msg, "update_id": i})
                if i == 1:
                    self.assertTrue(first.wait(2))
            try:
                self.assertTrue(other.wait(2))
                self.assertFalse(observed)
            finally:
                resume.set()
        self.assertIn("Парус", observed[0])
        self.assertFalse(agent._tails)


class EvidenceTests(TestCase):
    def test_one_date_does_not_confirm_a_weekly_schedule(self):
        answer = dict(found=True, ids=[1], items=[], summary="Встречи по четвергам.")
        with self.assertRaises(IncompleteAnswer):
            verify(answer, {1: dict(body="Встреча в четверг.")}, (None, None))
        verify(answer, {1: dict(body="Встречаемся каждый четверг.")}, (None, None))

    def test_cited_facts_only(self):
        sources = {
            1: dict(body="8 декабря 2026 года в 9:15. Вход 5 евро."),
            2: dict(body="В 18:00. Вход 4 евро."),
        }
        answer = dict(found=True, ids=[1], items=[], summary="08.12.2026 в 09:15, 5 EUR.")
        verify(answer, sources, (None, None))
        for bad in ["9 декабря", "2025-12-08", "18:00", "4 евро", "5 долларов"]:
            with self.subTest(bad=bad), self.assertRaises(IncompleteAnswer):
                verify(dict(answer, summary=bad), sources, (None, None))
        with self.assertRaises(IncompleteAnswer):
            verify(dict(answer, items=[dict(text="5 евро", ids=[2])]), sources, (None, None))

    def test_thread(self):
        rows = [
            dict(message_id=4, reply_to_message_id=3, body="Вход со двора."),
            dict(message_id=3, reply_to_message_id=1, body="Перенос."),
            dict(message_id=1, body="Клуб «Река»."),
            dict(message_id=2, body="Клуб «Море»."),
        ]
        self.assertEqual(matching_thread(rows, "Река", set()), rows[:3])

    def test_repair(self):
        agent = object.__new__(bot.TelegramReplies)
        agent._select_sources = lambda *_: dict(chat=True, topics=[])
        agent.chat_id = -100123
        agent.username = "bot"
        agent.public_username = ""
        bad = dict(found=True, summary="В 15:00.", ids=[1])
        with (
            patch.object(bot, "clean", side_effect=lambda s: CleanText(s, s)),
            patch.object(bot, "search", return_value=[dict(message_id=33, body="В 18:00.")]),
            patch.object(
                agent,
                "ask_subq",
                side_effect=[(bad, 1), (dict(bad, summary="В 18:00."), 1), (bad, 1), (bad, 1)],
            ),
        ):
            self.assertIn("18:00", agent.answer("group", "Когда?"))
            self.assertEqual(agent.answer("group", "Когда?"), bot.UNAVAILABLE)
