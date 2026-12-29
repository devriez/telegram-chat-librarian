import json
import re
from unittest import TestCase
from unittest.mock import patch

from src.librarian.answers import telegram_reply as replies
from src.librarian.privacy.redaction import RedactionError, redact
from src.librarian.retrieval import semantic_search
from src.librarian.telegram import telegram_collect as collector

CHAT = -100111222333
SECRET = b"x" * 32


def update(**fields):
    return {
        "update_id": 25,
        "message": {
            "chat": {"id": CHAT, "type": "supergroup", "title": "Private group"},
            "from": {"id": 99887766, "first_name": "Private name"},
            "date": 1234,
            "message_id": 8543,
            "reply_to_message": {"message_id": 1456, "text": "Private quote"},
            **fields,
        },
    }


def rules_only(text):
    return redact(text, lambda _: [])


def payload(call):
    return json.loads(bytes.fromhex(re.search("decode\\('([a-f0-9]+)'", call.args[0])[1]))


class IngestionTests(TestCase):
    def test_caption_and_author(self):
        item = update(caption="Анна, заявка EKS от @test_demo")
        with patch.object(collector, "psql") as sql, patch.object(collector, "clean", rules_only):
            collector.store_message(item, CHAT, SECRET)
            collector.store_message(item, CHAT, SECRET)
            item["message"]["chat"]["id"] = CHAT - 1
            collector.store_message(item, CHAT - 1, SECRET)
        row, same, other = map(payload, sql.call_args_list)
        self.assertEqual(row["body"], "[PII], заявка EKS от [PII]")
        self.assertEqual(row["search_body"], ", заявка EKS от")
        self.assertEqual(row["status"], "clean")
        self.assertEqual(row["reply_to_message_id"], 1456)
        self.assertEqual(row["author_key"], same["author_key"])
        self.assertNotEqual(row["author_key"], other["author_key"])
        self.assertNotRegex(str(row), "Private|99887766|Анна|test_demo")

    def test_failed_edit_and_removed_caption(self):
        item = update(text="Sensitive")
        item["edited_message"] = item.pop("message")
        with (
            patch.object(collector, "psql") as sql,
            patch.object(collector, "clean", side_effect=RedactionError),
        ):
            collector.store_message(item, CHAT, SECRET)
            del item["edited_message"]["text"]
            collector.store_message(item, CHAT, SECRET)
        rows = list(map(payload, sql.call_args_list))
        self.assertEqual([r["status"] for r in rows], ["pending", "failed", "empty"])
        self.assertTrue(all(not r["body"] and not r["search_body"] for r in rows))

    def test_questions_and_other_chats_not_indexed(self):
        with patch.object(collector, "psql") as sql, patch.object(collector, "clean") as clean:
            collector.store_message(
                update(text="@Test_bot EKS?"), CHAT, SECRET, username="test_bot"
            )
            collector.store_message(update(text="test"), CHAT - 1, SECRET)
            collector.store_message(
                update(text="test", chat={"id": CHAT, "type": "private"}), CHAT, SECRET
            )
            sql.assert_not_called()
            clean.assert_not_called()

    def test_no_cloud_embeddings(self):
        with (
            patch("src.librarian.embeddings.embeddings.embed") as embed,
            patch(
                "src.librarian.embeddings.minilm.encode",
                side_effect=semantic_search.minilm.ModelError,
            ),
            patch.object(semantic_search, "psql", return_value="[]"),
        ):
            self.assertEqual(semantic_search.search(CHAT, "EKS"), [])
            embed.assert_not_called()

    def test_question_failure_blocks_search_and_subq(self):
        agent = object.__new__(replies.TelegramReplies)
        with (
            patch.object(replies, "clean", side_effect=RedactionError),
            patch.object(replies, "search") as search,
            patch.object(agent, "ask_subq") as ask,
        ):
            self.assertIn("без личных данных", agent.answer("private", "Sensitive"))
            search.assert_not_called()
            ask.assert_not_called()

    def test_references_round_trip_without_telegram_identifiers(self):
        agent = object.__new__(replies.TelegramReplies)
        agent.chat_id, agent.username, agent.public_username = CHAT, "test_bot", ""
        row = dict(
            message_id=8543, reply_to_message_id=1456, body="Заявка EKS", author_name="Private name"
        )
        parent = dict(message_id=1456, body="Заявка принята.", sent_at="2026-01-01T10:00:00+01:00")
        with (
            patch.object(replies, "clean", rules_only),
            patch.object(replies, "search", return_value=[row]) as search,
            patch.object(replies, "read_message", return_value=parent) as read,
            patch.object(
                agent,
                "ask_subq",
                side_effect=[
                    (dict(chat=True, topics=[]), 0),
                    (dict(action="get_message", message="2"), 0),
                    (dict(found=True, summary="Заявка принята.", ids=[2], items=[]), 0),
                ],
            ) as ask,
        ):
            result = agent.answer("group", "Анна, где заявка EKS?")
        self.assertNotRegex(search.call_args.args[1], "Анна|PII")
        self.assertEqual(read.call_args.args[1], "1456")
        for call in ask.call_args_list:
            context = call.args[1]
            self.assertNotRegex(str(context.get("messages", [])), "Private name|8543|1456")
            self.assertNotIn("Анна", str(context))
        self.assertIn("/1456", result)
