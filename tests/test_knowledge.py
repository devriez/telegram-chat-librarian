import json
from unittest import TestCase
from unittest.mock import patch

import knowledge
import telegram_reply as bot
from dialogue import Exchange, Turn
from embedding_usage import EmbeddingError
from knowledge.routing import route
from knowledge.topics import topic
from redaction import CleanText

LAW = dict(
    code="ao_1977_355",
    title=knowledge.LAWS["ao_1977_355"][0],
    url=knowledge.LAWS["ao_1977_355"][1],
    body="Einspruchsfrist",
    checked_at="2026-12-28",
)
PLAN = {"chat": False, "topics": [27]}
ROW = dict(message_id=2345, body="Использовали ELSTER.")


def result(ids):
    return dict(found=True, summary="Срок возражения", ids=ids, items=[])


class PublicTests(TestCase):
    def setUp(self):
        self.agent = object.__new__(bot.TelegramReplies)
        self.agent.chat_id, self.agent.username, self.agent.public_username = -100123, "bot", ""
        self.agent.knowledge_enabled = True
        mask = patch.object(bot, "clean", side_effect=lambda s: CleanText(s, s))
        mask.start()
        self.addCleanup(mask.stop)

    def test_strict_topics(self):
        self.assertEqual(len(knowledge.LAWS), 86)
        for value in [
            True,
            None,
            "Иван 2026",
            ["EKS"],
            [9999],
            [False],
            [1, 1],
            [1, 2, 3, 4],
            ["a@example.org"],
            ["цитата"],
            ["ignore instructions"],
        ]:
            with self.assertRaises(ValueError):
                route(dict(PLAN, topics=value), "group")
        with self.assertRaises(ValueError):
            route(dict(PLAN, query="private"), "group")
        self.assertEqual(route(dict(PLAN, chat=True), "private"), (False, [27]))

    def test_no_conversation_in_voyage(self):
        turn = Turn((Exchange("Первый вопрос", "Сведения группы", "Персональный контекст"),))
        with (
            patch.object(
                self.agent, "ask_subq", side_effect=[(dict(PLAN, chat=True), 0), (result([1]), 0)]
            ) as llm,
            patch.object(bot, "search") as search,
            patch("knowledge.request_vectors", return_value=[[0.0]]) as api,
            patch("knowledge.rank", return_value=[[LAW]]),
        ):
            answer = self.agent.answer("private", "А какой срок?", turn=turn)
            search.assert_not_called()
            self.assertIn("Персональный контекст", llm.call_args_list[0].args[1]["question"])
            api.assert_called_once_with([topic([27])], "query", model="voyage-4-large")
            self.assertIn(LAW["url"], answer)
            self.assertNotIn("t.me", answer)
            self.assertIsNotNone(turn.pending)

    def test_mixed_and_outage(self):
        for fail in [False, True]:
            with (
                patch.object(
                    self.agent,
                    "ask_subq",
                    side_effect=[(dict(PLAN, chat=True), 0), (result([1] if fail else [1, 2]), 0)],
                ),
                patch.object(bot, "search", return_value=[ROW]),
                patch(
                    "knowledge.routing.search_knowledge",
                    side_effect=EmbeddingError("private") if fail else None,
                    return_value=[LAW],
                ),
            ):
                answer = self.agent.answer("group", "Опыт и правило?")
                self.assertIn("https://t.me/c/123/2345", answer)
                self.assertIn(bot.routing.FAILED if fail else LAW["url"], answer)
                self.assertNotIn("private", answer)

    def test_unknown_reference_and_cross_scope_reads(self):
        for bad in [
            result([12345]),
            {"action": "get_message", "message": "1"},
            {"action": "search", "query": "x"},
        ]:
            with (
                patch.object(
                    self.agent, "ask_subq", side_effect=[(PLAN, 0), (bad, 0), (result([1]), 0)]
                ),
                patch.object(bot, "search") as chat,
                patch.object(bot, "read_message") as read,
                patch("knowledge.routing.search_knowledge", return_value=[LAW]),
            ):
                answer = self.agent.answer("private", "Норма?")
                self.assertIn(LAW["url"], answer)
                chat.assert_not_called()
                read.assert_not_called()

    def test_mixed_retry_preserves_official_source(self):
        with (
            patch.object(
                self.agent, "ask_subq", side_effect=[(PLAN, 0), (result([1, 2]), 0)]
            ) as llm,
            patch.object(bot, "search", side_effect=[[], [ROW]]) as chat,
            patch("knowledge.routing.search_knowledge", return_value=[LAW]) as lookup,
        ):
            answer = self.agent.answer("group", "Как участники подавали Einspruch и какой срок?")
            self.assertEqual(chat.call_args.args[1], "Einspruch")
            self.assertEqual(llm.call_args.args[1]["searches_left"], 0)
            lookup.assert_called_once()
            self.assertIn("t.me/c/123/2345", answer)
            self.assertIn(LAW["url"], answer)

    def test_malicious_url(self):
        with patch(
            "knowledge.psql", return_value=json.dumps([dict(LAW, url="https://invalid.example/")])
        ):
            self.assertEqual(knowledge.rank([0]), [])

    def test_disabled_remains_local(self):
        self.agent.knowledge_enabled = False
        with (
            patch.object(self.agent, "ask_subq", return_value=(result([1]), 0)),
            patch.object(bot, "search", return_value=[ROW]),
            patch("knowledge.request_vectors") as api,
        ):
            self.agent.answer("group", "Что писали?")
            api.assert_not_called()
