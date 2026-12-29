"""Offline Telegram routing, branch memory and free conversation."""

import time
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import patch

import telegram_collect
import telegram_reply as bot
from conversation import calculate
from dialogue import TTL, DialogueMemory, Turn, branch_key, conversation_key
from redaction import CleanText
from reply_protocol import IncompleteAnswer

CHAT = -100123
MISS = {"action": "no_answer"}
ROW = {"message_id": 88, "body": "Билет стоит 20 евро."}


def message(user=1, parent=100, topic=4):
    return {
        "chat": {"id": CHAT, "type": "supergroup"},
        "from": {"id": user},
        "message_id": 101,
        "message_thread_id": topic,
        "is_topic_message": True,
        "text": "Пересмотри вывод",
        "reply_to_message": {
            "message_id": parent,
            "from": {"id": 99, "is_bot": True, "username": "Bot"},
            "text": "raw quote",
        },
    }


class ConversationTests(TestCase):
    def setUp(self):
        self.agent = object.__new__(bot.TelegramReplies)
        self.agent.chat_id, self.agent.username, self.agent.public_username = CHAT, "bot", ""
        self.agent.token, self.agent.private_enabled = "fake", False
        self.agent.memory = DialogueMemory()
        self.enterContext(patch("dialogue.Timer"))
        self.enterContext(patch.object(bot, "clean", side_effect=lambda s: CleanText(s, s)))
        self.ask = self.enterContext(patch.object(self.agent, "ask_subq"))
        self.search = self.enterContext(patch.object(bot, "search", return_value=[]))

    def responses(self, *values):
        self.ask.side_effect = [(v, 0) for v in values]

    def test_only_direct_replies_and_mentions(self):
        msg = message()

        def route():
            return bot.question_from({"message": msg}, CHAT, "bot", False)

        self.assertEqual(route(), ("group", msg["text"]))
        with patch.object(telegram_collect, "psql") as sql:
            telegram_collect.store_message({"message": msg}, CHAT, b"secret", username="bot")
            sql.assert_not_called()
        msg["reply_to_message"]["from"]["username"] = "other"
        self.assertIsNone(route())
        msg["text"] = "@Bot Привет"
        self.assertEqual(route(), ("group", "Привет"))
        msg["from"]["is_bot"] = True
        self.assertIsNone(route())

    def test_follow_up_from_another_user_and_sibling_branch(self):
        msg = message()
        del msg["reply_to_message"]
        self.responses(MISS, {"text": "Цена зависит от срока."}, MISS, {"text": "Тогда дешевле."})
        with (
            ThreadPoolExecutor(1) as self.agent.answers,
            patch.object(bot.subq_usage, "question"),
            patch.object(bot, "telegram", side_effect=[{"message_id": 100}, {"message_id": 102}]),
        ):
            for i, current in enumerate([msg, message(user=2)]):
                self.agent.deliver(
                    {"message": current, "update_id": i},
                    "group",
                    ["Сравни подписки", "Лимиты временные"][i],
                    time.monotonic(),
                )
        context = self.ask.call_args.args[1]
        self.assertEqual(context["dialogue"][0]["answer"], "Цена зависит от срока.")
        self.assertNotIn("raw quote", str(context))

        def branch(**kwargs):
            return self.agent.memory.for_message(message(**kwargs), "bot").previous

        self.assertEqual(len(branch(user=3)), 1)
        self.assertEqual(len(branch(parent=102)), 2)
        self.assertFalse(branch(topic=5))
        self.assertFalse(branch(parent=999))
        self.agent.memory.clear()
        self.assertFalse(branch())

    def test_window_and_expiry(self):
        memory = self.agent.memory
        with patch("dialogue.time.monotonic", return_value=0) as clock:
            for i in range(8):
                clock.return_value = i
                msg = message(parent=100 + i)
                turn = memory.for_message(msg, "bot")
                turn.remember(str(i), "ok")
                memory.commit(conversation_key(msg), turn, branch_key(msg, 101 + i))

            def recent():
                return memory.for_message(message(parent=108), "bot").previous

            self.assertEqual([x.question for x in recent()], list("234567"))
            clock.return_value = TTL + 5
            self.assertEqual([x.question for x in recent()], list("67"))

    def test_no_hits_with_planner(self):
        self.agent.knowledge_enabled = True
        self.responses(
            {"chat": False, "topics": []}, MISS, {"text": "Привет! <b> https://t.me/fake/1"}
        )
        result = self.agent.answer("group", "Привет!")
        self.assertEqual(self.search.call_count, 2)
        self.assertIn("Привет! &lt;b&gt;", result)
        self.assertNotIn("t.me", result)

    def test_unrelated_matches_do_not_enter_conversation(self):
        self.search.return_value = [ROW]
        self.responses(MISS, MISS, {"text": "Какой жанр тебе нравится?"})
        self.assertIn("жанр", self.agent.answer("group", "Что почитать?"))
        self.assertNotIn(ROW["body"], str(self.ask.call_args))
        self.assertEqual(self.search.call_count, 2)

    def test_chat_as_a_subject_is_not_a_history_request(self):
        self.responses(MISS, {"text": "Расскажи о своих увлечениях."})
        reply = self.agent.answer("group", "Как представиться в чате?")
        self.assertIn("увлечениях", reply)

    def test_invalid_fallback_cannot_add_a_citation(self):
        self.responses(MISS, {"text": "Ответ", "ids": [1]})
        self.assertEqual(self.agent.answer("group", "Как дела?"), bot.UNAVAILABLE)

    def test_history_and_official_misses(self):
        self.responses(MISS)
        self.assertEqual(self.agent.answer("group", "Что писали про Марс?"), bot.NO_ANSWER)
        self.agent.knowledge_enabled = True
        self.responses({"chat": False, "topics": [27]})
        with patch("knowledge.routing.search_knowledge", return_value=[]):
            self.assertEqual(self.agent.answer("group", "Какой срок?"), bot.routing.MISSING)

    def test_source_and_calculation(self):
        self.responses(
            {"found": True, "summary": "Билет стоит 20 евро.", "ids": [1], "discuss": True},
            {"expressions": ["3*20"]},
            {"text": "За троих выйдет 60 евро."},
        )
        with patch.object(bot, "read_message", return_value=ROW) as read:
            reply = self.agent.answer("group", "Сколько за троих?", turn=Turn(quoted_id=88))
        read.assert_called_once_with(CHAT, "88", include_author=True)
        self.assertEqual(self.ask.call_args_list[0].args[1]["quoted_message"], 1)
        self.assertEqual(self.ask.call_args.args[1]["results"], [("3*20", "60")])
        self.assertIn("t.me/c/123/88", reply)
        self.assertIn("</details><p>За троих", reply)

    def test_unavailable_parent_is_not_copied(self):
        msg = message()
        msg["reply_to_message"]["from"] = {"id": 42}
        turn = self.agent.memory.for_message(msg, "bot")
        self.responses(MISS, {"text": "Уточни, что сравнить?"})
        with patch.object(bot, "read_message", return_value=None):
            reply = self.agent.answer("group", "Сравни это", turn=turn)
        self.assertNotIn("raw quote", str(self.ask.call_args_list))
        self.assertNotIn("href", reply)

    def test_failed_search_never_triggers_conversation(self):
        self.search.side_effect = OSError()
        with self.assertRaises(OSError):
            self.agent.answer("group", "Привет")
        self.ask.assert_not_called()

    def test_calculation_limits(self):
        self.assertEqual(calculate(" (100-2*20)*12 "), "720")
        self.assertEqual(calculate("0.1+0.2"), "0.3")
        for bad in ["1/0", "2**30", "1//2", "abc()", "1" * 101, "()", None]:
            with self.assertRaises(IncompleteAnswer):
                calculate(bad)
