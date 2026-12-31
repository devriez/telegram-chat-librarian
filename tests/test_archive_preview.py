"""Owner-only archive preview boundaries. No network or database."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.librarian.answers import telegram_reply as bot
from src.librarian.answers import universal_agent as agent
from src.librarian.dialogue.dialogue import Turn
from src.librarian.privacy import withdrawals
from src.librarian.privacy.redaction import CleanText
from src.librarian.telegram.archive_preview import ArchivePreview

DEST = -100123
SOURCE = -100456
MESSAGE = dict(chat=dict(id=DEST, type="supergroup"), message_id=11, **{"from": {"id": 7}})
OWNER = dict(status="creator", user=dict(id=7))


class PreviewTests(TestCase):
    def setUp(self):
        self.bot = object.__new__(agent.UniversalAgent)
        self.bot.chat_id = DEST
        self.bot.preview = ArchivePreview(DEST, SOURCE)
        self.bot.username = "bot"
        self.bot.public_username = "testgroup"
        self.bot.private_enabled = True
        self.bot.token = "fake"
        self.bot.knowledge_enabled = False

    def test_scope(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(ArchivePreview.load(root, DEST))
            path = root / "archive-preview.json"
            path.write_text(json.dumps(dict(destination=DEST, source=SOURCE)))
            self.assertEqual(ArchivePreview.load(root, DEST), self.bot.preview)
            with self.assertRaises(ValueError):
                ArchivePreview.load(root, SOURCE)
            for value in (DEST, 3, "42", None):
                path.write_text(json.dumps(dict(destination=DEST, source=value)))
                with self.assertRaises(ValueError):
                    ArchivePreview.load(root, DEST)

    def test_owner_only(self):
        for result in (
            [OWNER, 3],
            [dict(OWNER, status="member")],
            [OSError()],
            [OWNER, TimeoutError()],
        ):
            self.assertFalse(self.bot.preview.permits(Mock(side_effect=result), "", MESSAGE))
        for chat in (
            dict(id=DEST, type="private"),
            dict(id=SOURCE, type="group"),
            dict(MESSAGE["chat"], username="public"),
        ):
            api = Mock()
            self.assertFalse(self.bot.preview.permits(api, "", dict(MESSAGE, chat=chat)))
            api.assert_not_called()

    def test_access_rechecked_before_send(self):
        for counts, expected in [
            ([OWNER, 3], 0),
            ([OWNER, 2, OWNER, 3], 1),
            ([OWNER, 2, OWNER, 2, {}], 1),
        ]:
            with (
                ThreadPoolExecutor(1) as self.bot.answers,
                patch.object(bot, "telegram", side_effect=counts) as api,
                patch.object(bot.subq_usage, "question"),
                patch.object(self.bot, "answer", return_value="Ответ") as answer,
            ):
                self.bot.deliver(
                    dict(update_id=1, message=MESSAGE), "group", "Вопрос", time.monotonic()
                )
                self.assertEqual(answer.call_count, expected)
                sends = [c for c in api.call_args_list if c.args[1] == "sendRichMessage"]
                self.assertEqual(len(sends), int(len(counts) == 5))
                if sends:
                    self.assertTrue(sends[0].args[2]["protect_content"])
                    self.assertEqual(sends[0].args[2]["chat_id"], DEST)

    def test_archive_citations_and_parent_scope(self):
        row = dict(message_id=321, body="В музее.", reply_to_message_id=322)
        with (
            patch.object(agent, "clean", side_effect=lambda text: CleanText(text, text)),
            patch.object(agent, "search", return_value=[row]) as search,
            patch.object(
                agent, "read_message", return_value=dict(message_id=322, body="Где?")
            ) as read,
            patch.object(
                self.bot,
                "ask_subq",
                side_effect=[
                    (dict(action="search_chat"), 0),
                    (dict(action="get_message", message=2), 0),
                    (dict(action="answer", text="В музее.", ids=[1]), 0),
                ],
            ),
        ):
            answer = self.bot.answer("group", "Где встреча?", turn=Turn(quoted_id=11))
            self.assertTrue(search.call_args.kwargs["archive_preview"])
            self.assertEqual(search.call_args.args[0], SOURCE)
            read.assert_called_once_with(SOURCE, "322", include_author=True)
            self.assertIn("https://t.me/c/456/321", answer)
            self.assertNotIn("testgroup", answer)

    def test_amount_and_reply_survive_preview(self):
        rows = [
            dict(message_id=321, body="Сколько стоит билет?"),
            dict(message_id=322, body="12500 евро со скидкой. @example", reply_to_message_id=321),
        ]
        with (
            patch.object(agent, "clean", side_effect=lambda text: CleanText(text, text)),
            patch.object(agent, "search", return_value=rows),
            patch.object(
                self.bot,
                "ask_subq",
                side_effect=[
                    (dict(action="search_chat"), 0),
                    (dict(action="answer", text="Со скидкой 12500 евро.", ids=[2]), 0),
                ],
            ) as ask,
        ):
            answer = self.bot.answer("group", "Сколько стоит билет?")
            messages = ask.call_args.args[1]["messages"]
            self.assertEqual(messages[1]["body"], "12500 евро со скидкой. [PII]")
            self.assertEqual(messages[1]["reply_to_message_id"], messages[0]["message_id"])
            self.assertIn("12500", answer)

    def test_public_service_name_still_passes_through_detector(self):
        with patch.object(
            agent, "clean", return_value=CleanText("WG-Gesucht [PII]", "WG-Gesucht")
        ) as detector:
            self.assertEqual(agent.clean_reply("WG GESUCHT @example"), "WG-Gesucht [PII]")
            detector.assert_called_once_with("WG-Gesucht @example")

    def test_omit_masking_commentary(self):
        for phrase in ("со скрытыми данными", "название скрыто", "данные были обезличены"):
            with (
                self.subTest(phrase=phrase),
                patch.object(agent, "clean", side_effect=lambda text: CleanText(text, text)),
                patch.object(agent, "search", return_value=[dict(message_id=321, body="В музее.")]),
                patch.object(
                    self.bot,
                    "ask_subq",
                    side_effect=[
                        (dict(action="search_chat"), 0),
                        (
                            dict(action="answer", text=f"В музее. Ещё вариант, {phrase}.", ids=[1]),
                            0,
                        ),
                        (dict(action="answer", text="В музее.", ids=[1]), 0),
                    ],
                ) as ask,
            ):
                answer = self.bot.answer("group", "Где встреча?")
                self.assertIn("/321", answer)
                self.assertNotIn(phrase, answer)
                self.assertNotIn(phrase, str(ask.call_args.args[1]))
        self.assertIsNone(agent.MASK_NOTICE.search("Как открыть скрытые файлы?"))

    def test_archive_confirmation_is_bound_to_source(self):
        secret = b"x" * 32
        change = Mock()

        def send(text, source):
            msg = dict(MESSAGE, chat=dict(type="private", id=7), date=100, text=text)
            return withdrawals.command(msg, DEST, secret, "bot", change, {}, archive=source)

        with patch.object(withdrawals.time, "time", return_value=100):
            prompt = send("/optout", SOURCE)
            self.assertIn("архиве", prompt)
            code = prompt.splitlines()[-1]
            send(code, None)
            send(code, SOURCE - 1)
            change.assert_not_called()
            send(code, SOURCE)
            change.assert_called_once_with(
                withdrawals.author_digest(secret, DEST, 7),
                100,
                "out",
                archive_key=withdrawals.author_digest(secret, SOURCE, 7),
            )
