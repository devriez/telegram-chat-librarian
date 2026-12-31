"""Offline cutover and emergency pause checks."""

import io
import json
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from src.librarian.privacy import withdrawals
from src.librarian.privacy.redaction import CleanText
from src.librarian.telegram import telegram_collect as collector
from src.librarian.telegram.archive_preview import ArchivePreview


class CollectorModes(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(collector, "DATA_DIR", self.root))

    def test_scoped_opt_in(self):
        self.assertFalse(collector.live_d_enabled(-123, None))
        (self.root / "live-d.chat").write_text("-123\n")
        self.assertTrue(collector.live_d_enabled(-123, None))
        with self.assertRaises(ValueError):
            collector.live_d_enabled(-456, None)
        with self.assertRaises(ValueError):
            collector.live_d_enabled(-123, ArchivePreview(-123, -100456))

    def test_d_never_replaces_missing_privacy_state(self):
        (self.root / "live-d.chat").write_text("-123")
        with (
            patch.object(collector, "psql"),
            patch.object(collector, "setting", return_value="123:test"),
        ):
            with self.assertRaises(SystemExit):
                collector.collect(-123, answer=True)
            self.assertFalse((self.root / "author.secret").exists())
            collector.author_secret()
            with self.assertRaisesRegex(ValueError, "ledger"):
                collector.collect(-123, answer=True)

    def test_paused_preview_still_collects_and_purges_both_scopes(self):
        chat, archive = -123, -100456
        secret = collector.author_secret()
        (self.root / "replies.paused").touch()
        (self.root / "archive-preview.json").write_text(
            json.dumps(dict(destination=chat, source=archive))
        )
        with withdrawals.ledger(self.root, archive, secret, initialize=True):
            pass
        request = {
            "chat": {"id": 42, "type": "private"},
            "from": {"id": 42},
            "text": "/optout",
            "date": 100,
        }
        with patch.object(withdrawals.time, "time", return_value=100):
            code = withdrawals.command(request, chat, secret, "bot", None, {}, archive=archive)
        group = {
            "chat": {"id": chat, "type": "group"},
            "from": {"id": 42},
            "date": 101,
            "message_id": 1,
            "text": "пример",
        }
        events = [
            group,
            dict(group, text="@bot вопрос"),
            dict(request, text=code.splitlines()[-1]),
            dict(group, message_id=2),
        ]
        data = {"result": [dict(update_id=i, message=m) for i, m in enumerate(events, 1)]}
        with (
            patch.object(
                collector,
                "setting",
                side_effect=lambda k: "123:test" if k == "TELEGRAM_COLLECTOR_TOKEN" else "1",
            ),
            patch.object(
                collector,
                "urlopen",
                side_effect=[io.BytesIO(json.dumps(data).encode()), KeyboardInterrupt],
            ),
            patch.object(collector, "psql"),
            patch.object(collector, "_write") as write,
            patch.object(collector, "clean", return_value=CleanText("пример", "пример")),
            patch.object(collector, "Thread") as thread,
            patch(
                "src.librarian.answers.telegram_reply.telegram", return_value={"username": "bot"}
            ),
            patch("src.librarian.answers.universal_agent.UniversalAgent") as agent,
            self.assertRaises(KeyboardInterrupt),
        ):
            collector.collect(chat, answer=True)
        agent.assert_not_called()
        thread.assert_not_called()
        write.assert_called_once()
        for scope in (chat, archive):
            with withdrawals.ledger(self.root, scope, secret) as cuts:
                key = withdrawals.author_digest(secret, scope, 42)
                self.assertEqual(withdrawals.state(cuts, key), (100, scope == chat))
