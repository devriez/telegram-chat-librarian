"""Rehearse pg_dump recovery in a networkless PostgreSQL instance with synthetic data."""

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from src.librarian.embeddings import minilm
from src.librarian.privacy import withdrawals
from src.librarian.privacy.redaction import CleanText
from src.librarian.retrieval import semantic_search
from src.librarian.settings import ROOT
from src.librarian.telegram import telegram_collect


@skipUnless(os.getenv("RUN_RECOVERY_DRILL") == "1", "Requires local pgvector Docker image")
class RecoveryDrill(TestCase):
    def test_restore_with_later_withdrawal(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cid = subprocess.check_output(
            [
                "docker",
                "run",
                "-d",
                "--rm",
                "--pull=never",
                "--network=none",
                "--tmpfs",
                "/var/lib/postgresql/data:rw,size=512m",
                "-e",
                "POSTGRES_HOST_AUTH_METHOD=trust",
                "pgvector/pgvector:pg17",
            ],
            text=True,
        ).strip()
        self.addCleanup(
            subprocess.check_call, ["docker", "stop", "-t", "5", cid], stdout=subprocess.DEVNULL
        )
        command = ["docker", "exec", "-i", "-u", "postgres", cid]
        for _ in range(60):
            if (
                subprocess.call(
                    [*command, "pg_isready", "-h", "127.0.0.1"], stdout=subprocess.DEVNULL
                )
                == 0
            ):
                break
            time.sleep(0.5)
        else:
            self.fail("Temporary PostgreSQL did not start")

        database = "postgres"

        def sql(statement):
            return subprocess.check_output(
                [*command, "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-d", database],
                input=statement,
                text=True,
            ).strip()

        sql((ROOT / "db/01-schema.sql").read_text())
        for migration in sorted((ROOT / "db/migrations").glob("*.sql")):
            sql(migration.read_text())
        chat, other = -100123, -100456
        secret = os.urandom(32)
        key = withdrawals.author_digest(secret, chat, 42)
        with withdrawals.ledger(root, chat, secret, initialize=True):
            pass
        sql(f"""INSERT INTO sources VALUES ({chat},'archive',false),({other},'foreign',true);
            INSERT INTO messages(chat_id,message_id,sent_at,author_key,body,search_body,redaction_status)
            VALUES ({chat},1,to_timestamp(100),'{key}','Билет?','билет','fixture'),
                   ({other},1,to_timestamp(100),'{key}','Билет чужой','билет','fixture');
            INSERT INTO chat_passages SELECT chat_id,1,'{minilm.INDEX}',0,
                encode(sha256(convert_to(search_body,'UTF8')),'hex'),array_fill(1::real,ARRAY[384])::vector FROM messages;
            INSERT INTO message_embeddings VALUES ({chat},1,'old','hash','[1]');
            INSERT INTO glossary_scans VALUES ({chat},1,'{{"term":1}}');
            INSERT INTO glossary_versions(chat_id,entries) VALUES ({chat},'{{"term":"x"}}');""")
        self.enterContext(patch.object(semantic_search, "psql", side_effect=sql))
        self.enterContext(patch.object(telegram_collect, "psql", side_effect=sql))
        self.enterContext(
            patch.object(telegram_collect, "clean", return_value=CleanText("Ответ", "ответ"))
        )
        self.enterContext(
            patch.object(semantic_search.glossary, "normalize", side_effect=lambda c, q, p: q)
        )
        encode = self.enterContext(patch.object(minilm, "encode", return_value=[[1.0] * 384]))

        def lookup():
            return [r["body"] for r in semantic_search.search(chat, "билет", rank_d=True)]

        self.assertEqual(lookup(), [])
        # Rehearse the transition from a static archive to live edits on synthetic data.
        sql(f"UPDATE sources SET search_enabled=true WHERE chat_id={chat}")
        reply = {
            "message_id": 2,
            "chat": {"id": chat, "type": "supergroup"},
            "from": {"id": 43},
            "text": "Ответ",
            "date": 102,
            "reply_to_message": {"message_id": 1},
        }
        self.assertTrue(
            telegram_collect.store_message({"update_id": 1, "message": reply}, chat, secret)
        )
        self.assertCountEqual(lookup(), ["Билет?", "Ответ"])
        encode.side_effect = minilm.ModelError
        self.assertCountEqual(lookup(), ["Билет?", "Ответ"])
        self.assertTrue(
            telegram_collect.store_message(
                {"update_id": 2, "edited_message": dict(reply, text="", edit_date=105)},
                chat,
                secret,
            )
        )
        self.assertEqual(lookup(), ["Билет?"])
        sql(f"UPDATE sources SET search_enabled=false WHERE chat_id={chat}")
        snapshot = subprocess.check_output([*command, "pg_dump", "-Fc", database])
        with withdrawals.ledger(root, chat, secret, (key, 110, "out")):
            pass
        subprocess.check_call([*command, "createdb", "recovered"])
        database = "recovered"
        subprocess.run([*command, "pg_restore", "-1", "-d", database], input=snapshot, check=True)
        self.assertEqual(sql(f"SELECT search_enabled FROM sources WHERE chat_id={chat}"), "f")
        self.assertEqual(lookup(), [])
        with withdrawals.ledger(root, chat, secret) as cuts:
            for _ in range(2):
                sql(withdrawals.purge_sql(chat, cuts))
            self.assertFalse(withdrawals.permits(cuts, key, 150))
        for table in ("messages", "chat_passages", "message_embeddings", "glossary_scans"):
            self.assertEqual(
                sql(f"SELECT count(*) FROM {table} WHERE chat_id={chat} AND message_id=1"), "0"
            )
        self.assertEqual(
            json.loads(sql(f"SELECT entries FROM glossary_versions WHERE chat_id={chat}")), {}
        )
        self.assertEqual(sql(f"SELECT count(*) FROM chat_passages WHERE chat_id={other}"), "1")
        sql(f"UPDATE sources SET search_enabled=true WHERE chat_id={chat}")
        self.assertEqual(lookup(), [])
