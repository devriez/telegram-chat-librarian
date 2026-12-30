"""Offline Bot API interaction tests."""

from unittest import TestCase
from unittest.mock import Mock, patch

from src.librarian.privacy.withdrawals import author_digest
from src.librarian.telegram.telegram_menu import Menu

SECRET = b"s" * 32
GROUP = -100123


class MenuTests(TestCase):
    def setUp(self):
        self.api = Mock()
        self.change = Mock()
        self.menu = Menu(self.api, GROUP, SECRET, "ExampleBot")
        self.cuts = {}

    def send(self, text, group=False):
        msg = {"text": text, "from": {"id": 8}, "date": 30, "chat": {"type": "private", "id": 8}}
        if group:
            msg.update(
                chat={"type": "supergroup", "id": GROUP},
                is_topic_message=True,
                message_thread_id=12,
            )
        return self.menu.handle({"message": msg}, self.change, self.cuts)

    def click(self, data, user=8, owner=8):
        query = {
            "id": "query",
            "data": data,
            "from": {"id": user},
            "message": {
                "message_id": 19,
                "date": 1,
                "from": {"is_bot": True, "id": 900},
                "chat": {"type": "private", "id": owner},
            },
        }
        self.assertTrue(self.menu.handle({"callback_query": query}, self.change, self.cuts))

    def last(self):
        return self.api.call_args.args[1]

    def buttons(self):
        return [r[0]["callback_data"] for r in self.last()["reply_markup"]["inline_keyboard"]]

    def test_activity_notice_only_when_configured(self):
        self.send("/privacy")
        self.assertNotIn("расход токенов", self.last()["text"])
        self.menu.activity_alerts = True
        self.send("/privacy")
        self.assertIn("ваш Telegram ID", self.last()["text"])
        self.assertIn("расход токенов", self.last()["text"])

    def test_scopes_and_start(self):
        self.menu.register()
        direct, group, button = self.api.call_args_list
        self.assertEqual(direct.args[1]["scope"]["type"], "all_private_chats")
        self.assertEqual(len(direct.args[1]["commands"]), 6)
        self.assertEqual(group.args[1]["scope"], {"type": "chat", "chat_id": GROUP})
        self.assertEqual(group.args[0], "deleteMyCommands")
        self.assertEqual(button.args, ("setChatMenuButton", {"menu_button": {"type": "commands"}}))
        self.assertFalse(self.send("Вопрос"))
        self.send("/start")
        self.assertIn("@ExampleBot", self.last()["text"])
        self.assertEqual(self.buttons(), ["privacy"])
        self.send("/help")
        self.assertEqual(
            self.last()["text"],
            "В группе отметьте меня и задайте вопрос.\n\n@ExampleBot Как зарегистрировать Gewerbe?",
        )
        self.assertEqual(self.buttons(), ["privacy"])
        self.menu.private = True
        self.send("/start")
        self.assertIn("просто написать вопрос", self.last()["text"])

    def test_group_mentions_only(self):
        from src.librarian.answers.telegram_reply import question_from

        for text in (
            "/start",
            "/help",
            "/help@ExampleBot",
            "/start@ExampleBot extra",
            "/privacy",
            "/optin",
        ):
            self.assertTrue(self.send(text, True))
        self.api.assert_not_called()
        text = "@ExampleBot Как зарегистрировать Gewerbe?"
        self.assertFalse(self.send(text, True))
        update = {
            "message": {
                "chat": {"type": "supergroup", "id": GROUP},
                "from": {"id": 8},
                "text": text,
            }
        }
        self.assertEqual(
            question_from(update, GROUP, "ExampleBot", False),
            ("group", "Как зарегистрировать Gewerbe?"),
        )

    def test_no_public_status(self):
        self.cuts[author_digest(SECRET, GROUP, 8)] = {"until": 50, "paused": True}
        self.send("/privacy", True)
        self.send("/optout", True)
        self.send("/help@OtherBot", True)
        self.api.assert_not_called()
        self.send("/help@ExampleBot", True)
        self.api.assert_not_called()
        self.send("/start privacy")
        self.assertIn("выключена", self.last()["text"])
        self.assertEqual(self.buttons(), ["optin"])
        self.click("optin")
        self.click(self.buttons()[0])
        self.assertEqual(self.change.call_args.args[2], "in")

    def test_cancel_wrong_user_and_replay(self):
        self.send("/privacy")
        self.assertEqual(self.buttons(), ["delete_my_messages", "optout"])
        self.click("optout")
        yes, no = self.buttons()
        self.assertLessEqual(len(yes.encode()), 64)
        self.assertNotIn("/out_", self.last()["text"])
        self.click(yes, user=9)
        self.api.assert_called_with("answerCallbackQuery", {"callback_query_id": "query"})
        self.click(yes, user=9, owner=9)
        self.click(no)
        self.assertIn("отменено", self.last()["text"])
        self.click(yes)
        self.change.assert_not_called()
        with patch("time.time", return_value=200):
            self.send("/optout")
            confirm = self.buttons()[0]
        with patch("time.time", return_value=250):
            self.click(confirm)
            self.click(confirm)
        self.change.assert_called_once_with(author_digest(SECRET, GROUP, 8), 250, "out")

    def test_expiry_restart_and_edit_failure(self):
        with patch("time.monotonic", return_value=10):
            self.send("/delete_my_messages")
            confirm = self.buttons()[0]
        with patch("time.monotonic", return_value=611):
            self.click(confirm)
        self.assertIn("устарела", self.last()["text"])
        self.send("/delete_my_messages")
        confirm = self.buttons()[0]
        self.menu = Menu(self.api, GROUP, SECRET, "ExampleBot")
        self.click(confirm)
        self.change.assert_not_called()
        self.send("/delete_my_messages")
        confirm = self.buttons()[0]
        self.api.side_effect = [None, OSError(), None]
        self.click(confirm)
        self.assertEqual(self.change.call_args.args[2], "del")
        self.assertEqual(self.api.call_args.args[0], "sendMessage")
