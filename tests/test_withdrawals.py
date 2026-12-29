import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from scripts.archive import archive_worker as worker
from scripts.archive import import_archive as archive
from src.librarian.privacy import withdrawals as privacy
from src.librarian.privacy.redaction import CleanText
from src.librarian.telegram import telegram_collect as collector

CHAT = -1000000000888
SECRET = b"w" * 32
KEY = privacy.author_digest(SECRET, CHAT, 42)


class WithdrawalTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "author.secret").write_bytes(SECRET)
        for group in (CHAT, CHAT - 5, CHAT - 6):
            with privacy.ledger(self.root, group, SECRET, initialize=True):
                pass

    def test_self_only(self):
        delete = Mock()

        def send(text, user=42, date=101, **extra):
            message = {
                "chat": {"type": "private", "id": user},
                "from": {"id": user},
                "date": date,
                "text": text,
                **extra,
            }
            return privacy.command(message, CHAT, SECRET, "bot", delete, {})

        with patch.object(privacy.time, "time", return_value=100):
            confirm = send("/delete_my_messages").splitlines()[-1]
        send(confirm, user=43)
        send(confirm, date=701)
        send(confirm, forward_origin={"type": "user"})
        send(confirm, chat={"id": CHAT, "type": "supergroup"})
        send(confirm, chat={"id": 41, "type": "private"})
        send(confirm, sender_chat={"id": 42})
        delete.assert_not_called()
        send(confirm)
        delete.assert_called_once_with(KEY, 101, "del")

    def test_persist_intent_even_after_sql_failure(self):
        with self.assertRaises(OSError), privacy.ledger(self.root, CHAT, SECRET, (KEY, 100)):
            raise OSError()
        with privacy.ledger(self.root, CHAT, SECRET, (KEY, 99)) as cuts:
            self.assertEqual(cuts, {KEY: 100})
        with self.assertRaises(ValueError), privacy.ledger(self.root, CHAT, b"z" * 32):
            pass
        with privacy.ledger(self.root, CHAT - 1, SECRET, initialize=True) as cuts:
            self.assertFalse(cuts)

    def test_missing_ledger(self):
        (self.root / "withdrawals" / f"{CHAT}.json").unlink()
        for initialize in (False, True):
            with (
                self.assertRaises(ValueError),
                privacy.ledger(self.root, CHAT, SECRET, initialize=initialize),
            ):
                pass

    def test_during_inference(self):
        row = dict(chat_id=CHAT, message_id=1, author_id=42, sent_at=100)

        def during(*args):
            with privacy.ledger(self.root, CHAT, SECRET, (KEY, 100)):
                pass
            return [dict(message_id=1, author_key=KEY, sent_at=100)], [(CHAT, 1)]

        with (
            patch.object(worker, "DATA_DIR", self.root),
            patch.object(worker, "initialize", return_value=0),
            patch.object(worker, "load", return_value=([row], "scope")),
            patch.object(worker, "progress", return_value={}),
            patch.object(worker, "reconcile"),
            patch.object(worker, "encode_batch", side_effect=during),
            patch.object(worker, "commit_batch") as commit,
        ):
            worker.run(None, self.root, CHAT, 1, 0, Event())
            commit.assert_called_once_with(None, CHAT, "scope", 0, [], [], 1)

    def test_late_edit(self):
        message = {
            "message_id": 1,
            "date": 100,
            "edit_date": 199,
            "text": "test",
            "chat": {"id": CHAT, "type": "supergroup"},
            "from": {"id": 42},
        }
        with (
            patch.object(collector, "clean", return_value=CleanText("ok", "ok")) as clean,
            patch.object(collector, "_write"),
        ):
            collector.store_message(
                {"edited_message": message, "update_id": 42}, CHAT, SECRET, cutoffs={KEY: 100}
            )
            clean.assert_not_called()
            message["date"] = 101
            collector.store_message(
                {"message": message, "update_id": 43}, CHAT, SECRET, cutoffs={KEY: 100}
            )
            clean.assert_called_once()

    @skipUnless(os.getenv("RUN_ARCHIVE_FIXTURE") == "1", "Disposable PostgreSQL only")
    def test_purge_and_resume(self):
        items = [
            dict(id=i, from_id=f"user{user}", type="message", text="term", date_unixtime=str(sent))
            for i, user, sent in [(1, 42, 99), (2, 43, 99), (3, 42, 100), (4, 42, 101)]
        ]
        export = self.root / "result.json"
        export.write_text(json.dumps(dict(id=888, type="private_supergroup", messages=items)))
        report, rows = archive.read_export(export, CHAT)
        (self.root / "selection.json").write_text(
            json.dumps(dict(chat_id=CHAT, sha256=report["sha256"], message_ids=list(rows)))
        )
        with (
            patch.object(worker, "DATA_DIR", self.root),
            patch.object(archive, "DATA_DIR", self.root),
            patch.object(archive, "clean", return_value=CleanText("term", "term")),
            patch.object(worker.minilm, "encode", return_value=[[1.0] + [0.0] * 383]),
            archive.connect() as db,
        ):
            selected, fp = worker.load(self.root, CHAT, SECRET)
            worker.initialize(db, CHAT, fp, 4)
            batch, vectors = worker.encode_batch(selected[:2], SECRET, Event())
            worker.commit_batch(db, CHAT, fp, 0, batch, vectors)
            db.execute(
                "INSERT INTO message_embeddings VALUES (%s,1,'legacy','digest','[1]')", (CHAT,)
            )
            db.execute(
                """INSERT INTO glossary_scans VALUES (%s,1,'{"gone":1}'),(%s,2,'{"keep":1}')""",
                (CHAT, CHAT),
            )
            for active in (True, False):
                db.execute(
                    """INSERT INTO glossary_versions(chat_id,entries,active) VALUES (%s,'{"gone":"x","keep":"y"}',%s)""",
                    (CHAT, active),
                )
            with privacy.ledger(self.root, CHAT, SECRET, (KEY, 100)) as cuts:
                privacy.reconcile(db, CHAT, cuts)
                privacy.reconcile(db, CHAT, cuts)
            self.assertEqual(
                db.execute(
                    "SELECT entries FROM glossary_versions WHERE chat_id=%s", (CHAT,)
                ).fetchall(),
                [({"keep": "y"},)] * 2,
            )
            for table in ("glossary_scans", "chat_passages", "messages", "message_embeddings"):
                self.assertEqual(
                    db.execute(
                        f"SELECT message_id FROM {table} WHERE chat_id=%s", (CHAT,)
                    ).fetchall(),
                    [] if table == "message_embeddings" else [(2,)],
                )
            worker.run(db, self.root, CHAT, 1, 0, Event())
            info = worker.progress(db, CHAT, False)
            self.assertEqual(
                [info[k] for k in ("processed", "indexed", "excluded", "passages")], [4, 2, 2, 2]
            )
            self.assertEqual(
                db.execute(
                    "SELECT message_id FROM messages WHERE chat_id=%s ORDER BY 1", (CHAT,)
                ).fetchall(),
                [(2,), (4,)],
            )
            worker.run(db, self.root, CHAT, 1, 0, Event())

    @skipUnless(os.getenv("RUN_ARCHIVE_FIXTURE") == "1", "Disposable PostgreSQL only")
    def test_one_shot_reimport(self):
        chat = CHAT - 5
        row = dict(
            chat_id=chat,
            message_id=1,
            author_id=42,
            body="term",
            sent_at=100,
            telegram_revision=200,
            reply_to_message_id=None,
            topic_id=None,
        )
        with (
            patch.object(archive, "DATA_DIR", self.root),
            patch.object(archive, "clean", return_value=CleanText("term", "term")) as clean,
        ):
            self.assertEqual(archive.stage(chat, [row]), 1)
            with privacy.ledger(
                self.root, chat, SECRET, (privacy.author_digest(SECRET, chat, 42), 100)
            ):
                pass
            self.assertEqual(archive.stage(chat, [row]), 0)
            clean.assert_called_once()
            with archive.connect() as db:
                self.assertFalse(
                    db.execute("SELECT FROM messages WHERE chat_id=%s", (chat,)).fetchall()
                )

    def send(self, text, at, chat=CHAT, user=42):
        with privacy.ledger(self.root, chat, SECRET) as snapshot:
            pass

        def change(*request):
            with privacy.ledger(self.root, chat, SECRET, request):
                pass

        message = {
            "text": text,
            "date": at,
            "from": {"id": user},
            "chat": {"id": user, "type": "private"},
        }
        with patch.object(privacy.time, "time", return_value=at):
            return privacy.command(message, chat, SECRET, "bot", change, snapshot)

    def test_commands_and_old_confirmation(self):
        with privacy.ledger(self.root, CHAT, SECRET, (KEY, 55)):
            pass
        self.assertIn("включена", self.send("/privacy@bot", 80))
        out = self.send("/optout", 90).splitlines()[-1]
        self.assertIn("недействительно", self.send(out.replace("/out_", "/in_"), 91))
        self.assertIn("недействительно", self.send(out, 91, user=43))
        self.assertIn("выключена", self.send(out, 100))
        self.assertIn("выключена", self.send("/privacy", 101))
        self.assertIn("выключена", self.send("/delete_my_messages", 102))
        self.assertIn("включена", self.send("/privacy", 102, user=43))
        restore = self.send("/optin", 110).splitlines()[-1]
        self.assertIn("недействительно", self.send(restore, 711))
        self.assertIn("включена", self.send(restore, 120))
        self.assertIn("недействительно", self.send(out, 121))
        self.assertIn("недействительно", self.send(restore, 122))
        self.assertIn("уже включена", self.send("/optin", 123))
        with privacy.ledger(self.root, CHAT, SECRET) as cuts:
            self.assertEqual(privacy.state(cuts, KEY), (120, False))
            self.assertFalse(privacy.permits(cuts, KEY, 120))
            self.assertTrue(privacy.permits(cuts, KEY, 121))

    def test_collector_skips_questions_and_late_edits(self):
        import io
        from contextlib import nullcontext

        from src.librarian.answers import telegram_reply

        events = []

        def update(text, at, private=True, edit=False):
            msg = dict(
                text=text,
                date=at,
                chat=dict(type="private" if private else "supergroup", id=42 if private else CHAT),
                message_id=len(events) + 1,
            )
            msg["from"] = {"id": 42}
            events.append(
                {"update_id": len(events) + 1, "edited_message" if edit else "message": msg}
            )

        update("/optout", 90)
        update(self.send("/optout", 90).splitlines()[-1], 100)
        update("@bot test", 103, False)
        update("private question", 104)
        update("term", 105, False)
        update("/privacy", 106)
        update("/optin", 110)
        paused = {KEY: {"until": 100, "paused": True}}
        msg = {
            "from": {"id": 42},
            "chat": {"id": 42, "type": "private"},
            "text": "/optin",
            "date": 110,
        }
        with patch.object(privacy.time, "time", return_value=110):
            restore = privacy.command(msg, CHAT, SECRET, "bot", Mock(), paused).splitlines()[-1]
        update(restore, 120)
        update("old", 99, False, True)
        update("during pause", 107, False, True)
        update("fresh", 121, False)
        bot = Mock(username="bot", delivery_lock=nullcontext())
        with (
            patch.object(collector, "DATA_DIR", self.root),
            patch.object(
                collector,
                "setting",
                side_effect=lambda key: "123:fake" if key == "TELEGRAM_COLLECTOR_TOKEN" else "",
            ),
            patch.object(collector, "psql"),
            patch.object(collector, "_write") as write,
            patch.object(
                privacy.time, "time", side_effect=lambda: 90 if not bot.invalidate.called else 110
            ),
            patch.object(collector, "clean", return_value=CleanText("fresh", "fresh")) as clean,
            patch("src.librarian.answers.universal_agent.UniversalAgent", return_value=bot),
            patch.object(telegram_reply, "telegram"),
            patch.object(
                collector,
                "urlopen",
                side_effect=[
                    io.BytesIO(json.dumps({"result": events}).encode()),
                    KeyboardInterrupt,
                ],
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            collector.collect(CHAT, answer=True)
        clean.assert_called_once_with("fresh")
        write.assert_called_once()
        bot.handle.assert_called_once_with(events[-1])

    @skipUnless(os.getenv("RUN_ARCHIVE_FIXTURE") == "1", "Disposable PostgreSQL only")
    def test_optin_and_full_reimport(self):
        chat = CHAT - 6
        export = self.root / "result.json"
        items = [
            dict(id=i, from_id="user42", type="message", text=f"term{i}", date_unixtime=str(sent))
            for i, sent in enumerate([99, 101, 120, 121], 1)
        ]
        export.write_text(json.dumps(dict(id=894, type="private_supergroup", messages=items)))
        report, rows = archive.read_export(export, chat)
        (self.root / "selection.json").write_text(
            json.dumps(dict(chat_id=chat, sha256=report["sha256"], message_ids=list(rows)))
        )
        with (
            patch.object(worker, "DATA_DIR", self.root),
            patch.object(archive, "DATA_DIR", self.root),
            patch.object(archive, "clean", side_effect=lambda t: CleanText(t, t)) as clean,
            patch.object(worker.minilm, "encode", return_value=[[1.0] + [0.0] * 383]) as encode,
            archive.connect() as db,
        ):
            self.assertEqual(archive.stage(chat, [rows[1]]), 1)
            self.send(self.send("/optout", 90, chat).splitlines()[-1], 100, chat)
            clean.reset_mock()
            self.assertEqual(archive.stage(chat, list(rows.values())), 0)
            clean.assert_not_called()
            self.assertEqual(
                db.execute("SELECT count(*) FROM messages WHERE chat_id=%s", (chat,)).fetchone(),
                (0,),
            )
            self.send(self.send("/optin", 110, chat).splitlines()[-1], 120, chat)
            self.assertEqual(archive.stage(chat, list(rows.values())[:3]), 0)
            clean.assert_not_called()
            for _ in range(2):
                worker.run(db, self.root, chat, 2, 0, Event())
            clean.assert_called_once_with("term4")
            encode.assert_called_once_with("term4")
            for table in ("messages", "chat_passages"):
                self.assertEqual(
                    db.execute(
                        f"SELECT message_id FROM {table} WHERE chat_id=%s", (chat,)
                    ).fetchall(),
                    [(4,)],
                )
            self.assertEqual(worker.progress(db, chat, False)["excluded"], 3)
