"""Offline checks for D in the configured group, including live replies."""

from unittest import TestCase
from unittest.mock import patch

from src.librarian.answers import universal_agent as agent
from src.librarian.dialogue.dialogue import Turn
from src.librarian.privacy.redaction import CleanText
from src.librarian.telegram.archive_preview import ArchivePreview


class LiveDTests(TestCase):
    def setUp(self):
        self.bot = object.__new__(agent.UniversalAgent)
        self.bot.chat_id = -100123
        self.bot.username = "bot"
        self.bot.public_username = "examplegroup"
        self.bot.knowledge_enabled = False
        self.enterContext(patch.object(agent, "clean", side_effect=lambda s: CleanText(s, s)))
        self.ask = self.enterContext(patch.object(self.bot, "ask_subq"))
        self.search = self.enterContext(patch.object(agent, "search"))
        self.read = self.enterContext(patch.object(agent, "read_message"))

    def test_live_quote_and_reply_share_scope_and_outbound_filter(self):
        self.assertFalse(self.bot.live_d)
        self.bot.live_d = True
        self.read.return_value = dict(message_id=321, body="Сколько стоит билет? @example")
        self.search.return_value = [
            dict(message_id=321, body="Сколько стоит билет? @example"),
            dict(
                message_id=322, body="12500 евро. https://example.invalid", reply_to_message_id=321
            ),
            dict(message_id=323, body="Вот ещё: @example"),
        ]
        self.ask.side_effect = [
            (dict(action="search_chat"), 0),
            (dict(action="answer", text="Билет стоит 12500 евро.", ids=[2]), 0),
        ]
        result = self.bot.answer("group", "Сколько стоит билет?", turn=Turn(quoted_id=321))
        self.read.assert_called_once_with(-100123, "321", include_author=True)
        self.assertEqual(self.search.call_args.args[0], -100123)
        self.assertTrue(self.search.call_args.kwargs["rank_d"])
        instructions, context, _ = self.ask.call_args.args
        self.assertIn("reply_to_message_id", instructions)
        parent, reply = context["messages"]
        self.assertEqual(parent["body"], "Сколько стоит билет? [PII]")
        self.assertEqual(reply["body"], "12500 евро. [PII]")
        self.assertEqual(context["quoted_message"], parent["message_id"])
        self.assertEqual(reply["reply_to_message_id"], parent["message_id"])
        self.assertIn("https://t.me/examplegroup/322", result)

    def test_preview_still_owns_scope_when_live_d_enabled(self):
        self.bot.live_d = True
        self.bot.preview = ArchivePreview(-100123, -100456)
        self.search.return_value = [dict(message_id=322, body="В музее.")]
        self.ask.side_effect = [
            (dict(action="search_chat"), 0),
            (dict(action="answer", text="В музее.", ids=[1]), 0),
        ]
        result = self.bot.answer("group", "Где встреча?", turn=Turn(quoted_id=321))
        self.read.assert_not_called()
        self.assertEqual(self.search.call_args.args[0], -100456)
        self.assertIn("https://t.me/c/456/322", result)
        self.assertNotIn("examplegroup", result)

    def test_private_question_cannot_use_group_search(self):
        self.bot.live_d = True
        with patch.object(agent.TelegramReplies, "answer", return_value="Личный ответ"):
            self.assertEqual(self.bot.answer("private", "Где встреча?"), "Личный ответ")
        self.search.assert_not_called()
        self.read.assert_not_called()
