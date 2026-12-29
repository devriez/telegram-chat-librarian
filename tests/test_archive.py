import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, skipUnless
from unittest.mock import patch

from scripts.archive import archive_worker as worker
from scripts.archive import import_archive as archive
from src.librarian.privacy.redaction import RedactionError, redact
from src.librarian.privacy.withdrawals import ledger

CHAT = -1000000000123


def message(mid, **extra):
    return {
        "id": mid,
        "type": "message",
        "from": "Private",
        "from_id": "user42",
        "date_unixtime": "100",
        "text": ["EKS ", {"text": "@test_demo"}],
        **extra,
    }


def html(mid, content):
    return f"""<div class="message default joined" id="message{mid}"><div class="body">
        <div class="date details" title="1 мая 2022, 10:11:12"></div>{content}</div></div>"""


class ArchiveTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "result.json"
        with ledger(self.root, CHAT, b"x" * 32, initialize=True):
            pass

    def export(self, *messages):
        self.path.write_text(json.dumps(dict(id=123, type="private_supergroup", messages=messages)))
        return archive.read_export(self.path, CHAT)

    def test_html_cross_page_and_nested_preview(self):
        (self.root / "messages.html").write_text(
            html(1, '<div class="text">Private<br>text</div>')
            + '<div class="message service" id="message2"></div>'
        )

        def reply(mid, parent):
            return html(
                mid,
                f'<div class="reply_to details"><a href="messages.html#go_to_message{parent}">link</a></div><div class="text">OK</div>',
            )

        (self.root / "messages2.html").write_text(
            reply(3, 1)
            + reply(4, 2)
            + reply(5, 88)
            + html(6, '<div><div class="text">preview</div></div>')
            + html(7, '<div class="forwarded_from details"></div><div class="text">other</div>')
        )
        report = archive.preview_html(self.root)
        self.assertEqual(report["original_texts"], 4)
        self.assertEqual(report["replies_to_original_text"], 1)
        self.assertEqual(report["replies_to_service"], 1)
        self.assertEqual(report["replies_outside_export"], 1)
        self.assertNotIn("Private", str(report))
        (self.root / "messages.html").unlink()
        with self.assertRaises(ValueError):
            archive.preview_html(self.root)

    def test_strict_scope(self):
        report, rows = self.export(
            message(1, reply_to_message_id=8, topic_id=9),
            message(2, forwarded_from="Other"),
            message(3, from_id=None),
            message(4, text=""),
        )
        self.assertEqual(list(rows), [1])
        self.assertNotIn("Private", str(rows))
        self.assertNotIn("test_demo", str(report))
        selection = self.root / "selection.json"
        for ids in ([1, 1], [True], [2], [], [3], [4]):
            selection.write_text(
                json.dumps(dict(chat_id=CHAT, sha256=report["sha256"], message_ids=ids))
            )
            with self.assertRaises(ValueError):
                archive.select_rows(selection, report["sha256"], CHAT, rows)
        selection.write_text(
            json.dumps(dict(chat_id=CHAT, sha256=report["sha256"], message_ids=[1]))
        )
        with self.assertRaises(ValueError):
            archive.select_rows(selection, "different", CHAT, rows)
        selected = archive.select_rows(selection, report["sha256"], CHAT, rows)
        with patch.object(archive, "clean", lambda text: redact(text, lambda _: [])):
            row = archive.prepare(selected[0], b"x" * 32)
        self.assertEqual((row["parent"], row["topic"]), (8, 9))
        self.assertEqual(row["body"], "EKS [PII]")
        self.assertNotIn("author_id", row)

    def test_reject_duplicate_and_wrong_group(self):
        with self.assertRaises(ValueError):
            self.export(message(1), message(1))
        with self.assertRaises(ValueError):
            archive.read_export(self.path, CHAT - 1)

    def test_redaction_failure_precedes_database(self):
        _, rows = self.export(message(1))
        (self.root / "author.secret").write_bytes(b"x" * 32)
        with (
            patch.object(archive, "DATA_DIR", self.root),
            patch.object(archive, "connect") as db,
            patch.object(archive, "clean", side_effect=RedactionError),
        ):
            with self.assertRaises(RedactionError):
                archive.stage(CHAT, list(rows.values()))
            db.assert_not_called()

    @skipUnless(os.getenv("RUN_ARCHIVE_FIXTURE") == "1", "Requires disposable fixture PostgreSQL")
    def test_fixture_postgres(self):
        (self.root / "author.secret").write_bytes(b"x" * 32)
        _, rows = self.export(message(1), message(2))
        with (
            patch.object(archive, "DATA_DIR", self.root),
            patch.object(archive, "clean", lambda text: redact(text, lambda _: [])),
            archive.connect() as db,
        ):
            self.assertEqual(archive.stage(CHAT, list(rows.values())), 2)
            self.assertEqual(archive.stage(CHAT, list(rows.values())), 0)
            self.assertEqual(
                db.execute(
                    "SELECT search_enabled FROM sources WHERE chat_id=%s", (CHAT,)
                ).fetchone(),
                (False,),
            )
            db.execute(
                "UPDATE messages SET telegram_update_id=2 WHERE chat_id=%s AND message_id=1",
                (CHAT,),
            )
            _, edited = self.export(
                message(1, edited_unixtime="200"), message(2, edited_unixtime="200")
            )
            self.assertEqual(archive.stage(CHAT, list(edited.values())), 1)
            self.assertEqual(
                db.execute(
                    "SELECT body,author_id,author_name,telegram_revision FROM messages WHERE chat_id=%s ORDER BY message_id",
                    (CHAT,),
                ).fetchall(),
                [("EKS [PII]", None, None, 100), ("EKS [PII]", None, None, 200)],
            )
            db.execute("UPDATE sources SET search_enabled=true WHERE chat_id=%s", (CHAT,))
            with self.assertRaises(ValueError):
                archive.stage(CHAT, list(rows.values()))

    def worker_input(self):
        report, _ = self.export(message(1), message(2), message(3))
        (self.root / "author.secret").write_bytes(b"x" * 32)
        (self.root / "selection.json").write_text(
            json.dumps(dict(chat_id=CHAT, sha256=report["sha256"], message_ids=[3, 1, 2]))
        )

    def test_worker_binding_and_throttle(self):
        self.worker_input()
        rows, key = worker.load(self.root, CHAT, b"x" * 32)
        self.assertEqual([r["message_id"] for r in rows], [1, 2, 3])
        self.assertNotEqual(key, worker.load(self.root, CHAT, b"y" * 32)[1])
        with patch.object(worker.minilm, "INDEX", "new"):
            self.assertNotEqual(key, worker.load(self.root, CHAT, b"x" * 32)[1])
        for batch, delay in [(0, 1), (65, 1), (1, -1), (2, float("nan"))]:
            with self.assertRaises(ValueError):
                worker.run(None, self.root, CHAT, batch, delay, Event())

    def test_worker_stop_during_inference(self):
        self.worker_input()
        stop = Event()

        def encode(text):
            self.assertNotIn("test_demo", text)
            stop.set()
            return [[1.0]]

        with (
            patch.object(worker, "DATA_DIR", self.root),
            patch.object(worker, "initialize", return_value=0),
            patch.object(worker, "progress", return_value={}),
            patch.object(worker, "commit_batch") as commit,
            patch.object(archive, "clean", lambda text: redact(text, lambda _: [])),
            patch.object(worker.minilm, "encode", encode),
        ):
            worker.run(None, self.root, CHAT, 2, 0, stop)
            commit.assert_not_called()

    @skipUnless(os.getenv("RUN_ARCHIVE_FIXTURE") == "1", "Requires disposable fixture PostgreSQL")
    def test_worker_transaction(self):
        self.worker_input()
        chat = CHAT - 1
        rows, _ = worker.load(self.root, CHAT, b"x" * 32)
        for row in rows:
            row["chat_id"] = chat
        with (
            patch.object(archive, "clean", lambda text: redact(text, lambda _: [])),
            patch.object(worker.minilm, "encode", return_value=[[1.0] + [0.0] * 383]),
            archive.connect() as db,
        ):
            self.assertEqual(worker.initialize(db, chat, "scope", 3), 0)
            with archive.connect() as other, self.assertRaises(RuntimeError):
                worker.initialize(other, chat, "scope", 3)
            batch, vectors = worker.encode_batch(rows[:2], b"x" * 32, Event())
            with self.assertRaises(RuntimeError):
                worker.commit_batch(db, chat, "wrong", 0, batch, vectors)
            self.assertEqual(worker.progress(db, chat, True)["processed"], 0)
            worker.commit_batch(db, chat, "scope", 0, batch, vectors)
        with archive.connect() as db:
            with self.assertRaises(ValueError):
                worker.initialize(db, chat, "changed", 3)
            self.assertEqual(worker.initialize(db, chat, "scope", 3), 2)
            self.assertEqual(worker.progress(db, chat, True)["passages"], 2)
            db.execute("UPDATE sources SET search_enabled=true WHERE chat_id=%s", (chat,))
            with self.assertRaises(ValueError):
                worker.initialize(db, chat, "scope", 3)
