import json
from unittest import TestCase
from unittest.mock import patch

from src.librarian import knowledge
from src.librarian.answers import telegram_reply as bot
from src.librarian.dialogue.dialogue import Exchange, Turn
from src.librarian.knowledge.routing import route
from src.librarian.privacy.redaction import CleanText
from src.librarian.usage.embedding_usage import EmbeddingError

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

    def test_private_history_is_closed_even_with_a_quote(self):
        for enabled in (False, True):
            self.agent.knowledge_enabled = enabled
            with (
                self.subTest(enabled=enabled),
                patch.object(bot, "search") as search,
                patch.object(bot, "read_message") as read,
                patch.object(
                    self.agent, "ask_subq", return_value=(dict(chat=True, topics=[]), 0)
                ) as ask,
            ):
                answer = self.agent.answer(
                    "private", "Что писали в группе?", turn=Turn(quoted_id=2345)
                )
                self.assertEqual(ask.call_count, int(enabled))
                self.assertEqual(
                    answer,
                    bot.routing.MISSING
                    if enabled
                    else "В личных сообщениях доступны только официальные источники. Сейчас они отключены.",
                )
                search.assert_not_called()
                read.assert_not_called()

    def test_private_public_results_cannot_open_chat_tools(self):
        for action in (dict(action="get_message", message="1"), dict(action="search", query="чат")):
            with (
                self.subTest(action=action),
                patch.object(bot, "search") as search,
                patch.object(bot, "read_message") as read,
                patch.object(bot.routing, "lookup", return_value=[LAW]),
                patch.object(
                    self.agent, "ask_subq", side_effect=[(PLAN, 0), (action, 0), (result([1]), 0)]
                ) as ask,
            ):
                answer = self.agent.answer("private", "Какая норма?", turn=Turn(quoted_id=2345))
                self.assertEqual(ask.call_count, 3)
                self.assertIn(LAW["url"], answer)
                self.assertNotIn("t.me", answer)
                search.assert_not_called()
                read.assert_not_called()

    def test_strict_topics(self):
        self.assertEqual(len(knowledge.LAWS), 92)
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
            patch("src.librarian.embeddings.embeddings.request_vectors") as api,
            patch("src.librarian.knowledge.topic_vectors", return_value={27: [0.0]}) as cached,
            patch("src.librarian.knowledge.rank", return_value=[[LAW]]),
        ):
            answer = self.agent.answer("private", "А какой срок?", turn=turn)
            search.assert_not_called()
            self.assertIn("Персональный контекст", llm.call_args_list[0].args[1]["question"])
            api.assert_not_called()
            cached.assert_called_once_with([27])
            self.assertIn(LAW["url"], answer)
            self.assertNotIn("t.me", answer)
            self.assertIsNotNone(turn.pending)

    def test_group_official_only_excludes_quoted_chat_from_evidence(self):
        with (
            patch.object(self.agent, "ask_subq", side_effect=[(PLAN, 0), (result([1]), 0)]) as llm,
            patch.object(bot, "read_message", return_value=ROW),
            patch.object(bot, "search") as chat,
            patch("src.librarian.knowledge.routing.search_knowledge", return_value=[LAW]) as lookup,
        ):
            answer = self.agent.answer(
                "group", "А какой срок по закону?", turn=Turn(quoted_id=2345)
            )
        chat.assert_not_called()
        lookup.assert_called_once_with([27], ())
        self.assertIn(LAW["url"], answer)
        self.assertNotIn("t.me", answer)
        self.assertEqual(llm.call_count, 2)
        self.assertEqual(llm.call_args_list[0].args[1]["quote"], ROW["body"])
        self.assertNotIn(ROW["body"], str(llm.call_args.args[1]))

    def test_private_cannot_take_direct_group_route(self):
        with (
            patch.object(self.agent, "ask_subq", return_value=({"text": "Привет"}, 0)),
            patch.object(bot, "search") as chat,
        ):
            self.assertEqual(self.agent.answer("private", "Привет"), bot.routing.FAILED)
            chat.assert_not_called()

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
                    "src.librarian.knowledge.routing.search_knowledge",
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
                patch("src.librarian.knowledge.routing.search_knowledge", return_value=[LAW]),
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
            patch("src.librarian.knowledge.routing.search_knowledge", return_value=[LAW]) as lookup,
        ):
            answer = self.agent.answer("group", "Как участники подавали Einspruch и какой срок?")
            self.assertEqual(chat.call_args.args[1], "Einspruch")
            self.assertEqual(llm.call_args.args[1]["searches_left"], 0)
            lookup.assert_called_once()
            self.assertIn("t.me/c/123/2345", answer)
            self.assertIn(LAW["url"], answer)

    def test_malicious_url(self):
        with patch(
            "src.librarian.knowledge.psql",
            return_value=json.dumps([dict(LAW, url="https://invalid.example/")]),
        ):
            self.assertEqual(knowledge.rank([0]), [])

    def test_disabled_remains_local(self):
        self.agent.knowledge_enabled = False
        with (
            patch.object(
                self.agent,
                "ask_subq",
                side_effect=[({"chat": True, "topics": []}, 0), (result([1]), 0)],
            ),
            patch.object(bot, "search", return_value=[ROW]),
            patch("src.librarian.embeddings.embeddings.request_vectors") as api,
        ):
            self.agent.answer("group", "Что писали?")
            api.assert_not_called()
