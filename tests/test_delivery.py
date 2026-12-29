from contextlib import redirect_stdout
from io import BytesIO, StringIO
from socket import gaierror
from ssl import SSLCertVerificationError
from unittest import TestCase
from unittest.mock import Mock, patch

from src.librarian.answers import telegram_reply as bot


class TelegramTransport(TestCase):
    def setUp(self):
        for target in ("time.sleep", "HTTPSConnection.connect"):
            p = (
                patch.object(bot.time, "sleep")
                if target == "time.sleep"
                else patch.object(bot.HTTPSConnection, "connect", autospec=True)
            )
            setattr(self, target.split(".")[1], p.start())
            self.addCleanup(p.stop)
        self.socket = Mock()
        self.socket.makefile.return_value = BytesIO(
            b'HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{"ok":true,"result":true}'
        )

    def test_retry_connect_sends_only_one_post(self):
        def connect(conn):
            if self.connect.call_count == 1:
                raise gaierror(-3, "secret text")
            conn.sock = self.socket

        self.connect.side_effect = connect
        with redirect_stdout(StringIO()) as log:
            self.assertTrue(bot.telegram("fake", "sendMessage", {"text": "example"}))
        self.assertNotIn("secret text", log.getvalue())
        self.assertIn("gaierror", log.getvalue())
        self.assertEqual(self.connect.call_count, 2)
        wire = b"".join(bytes(call.args[0]) for call in self.socket.sendall.call_args_list)
        self.assertEqual(wire.count(b"POST "), 1)
        self.assertEqual(wire.count(b"example"), 1)

    def test_no_retry_after_write(self):
        self.connect.side_effect = lambda conn: setattr(conn, "sock", self.socket)
        self.socket.makefile.return_value = BytesIO(b"")
        with self.assertRaises(OSError):
            bot.telegram("fake", "sendMessage", {})
        self.assertEqual(self.connect.call_count, 1)
        self.sleep.assert_not_called()

    def test_no_cert_retry(self):
        self.connect.side_effect = SSLCertVerificationError()
        with self.assertRaises(OSError):
            bot.telegram("fake", "sendMessage", {})
        self.sleep.assert_not_called()

    def test_retry_limit(self):
        self.connect.side_effect = ConnectionRefusedError()
        with self.assertRaises(OSError):
            bot.telegram("fake", "createChatInviteLink", {})
        self.assertEqual(self.connect.call_count, 3)

    def test_ping_offline(self):
        update = dict(
            message={"from": {"id": 1}, "chat": {"type": "private", "id": 1}, "text": "/ping"}
        )
        self.assertIsNone(bot.question_from(update, -1, "bot", False))
        args = bot.question_from(update, -1, "bot", True)
        with (
            patch.object(bot, "search") as search,
            patch.object(bot.TelegramReplies, "ask_subq") as subq,
        ):
            self.assertIn("работают", bot.TelegramReplies.answer(None, *args))
            search.assert_not_called()
            subq.assert_not_called()
