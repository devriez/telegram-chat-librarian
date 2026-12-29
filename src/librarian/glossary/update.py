"""One scheduled batch per chat and UTC month. Run inside the bot container."""

import argparse
import json
import time
from datetime import UTC, datetime

from src.librarian.embeddings import minilm
from src.librarian.glossary import SEED
from src.librarian.glossary.proposals import extract, propose, regression, validate
from src.librarian.privacy.local_redactor import clean
from src.librarian.settings import group_id, setting
from src.librarian.storage.database import connect


def scan(db, chat: int) -> None:
    while True:
        with db.transaction():
            rows = db.execute(
                f"""
                SELECT m.message_id, m.search_body FROM messages m
                JOIN sources s USING (chat_id)
                LEFT JOIN glossary_scans g USING (chat_id, message_id)
                WHERE m.chat_id=%s AND s.search_enabled AND m.author_key IS NOT NULL
                  AND m.redaction_status='clean' AND {minilm.ELIGIBLE}
                  AND g.message_id IS NULL ORDER BY m.message_id LIMIT 250 FOR UPDATE OF m
            """,
                (chat,),
            ).fetchall()
            if not rows:
                return
            with db.cursor() as cur:
                cur.executemany(
                    "INSERT INTO glossary_scans VALUES (%s,%s,%s)",
                    [(chat, mid, json.dumps(extract(text))) for mid, text in rows],
                )


def candidates(db, chat: int, current: dict) -> list[str]:
    limits = [
        int(setting("GLOSSARY_MIN_" + name, default))
        for name, default in [("USES", "5"), ("MESSAGES", "3"), ("AUTHORS", "3")]
    ]
    if min(limits) < 1:
        raise ValueError("Invalid glossary thresholds")
    rows = db.execute(
        f"""
        SELECT t.key FROM glossary_scans g JOIN messages m USING (chat_id,message_id)
        JOIN sources s USING (chat_id)
        CROSS JOIN LATERAL jsonb_each_text(g.counts) t
        WHERE g.chat_id=%s AND s.search_enabled AND m.redaction_status='clean'
            AND {minilm.ELIGIBLE} AND NOT (t.key=ANY(%s::text[]))
        GROUP BY t.key HAVING sum(t.value::int)>=%s AND count(*)>=%s
            AND count(DISTINCT m.author_key)>=%s
        ORDER BY sum(t.value::int) DESC, t.key LIMIT 64
    """,
        (chat, list(SEED.keys() | current.keys()), *limits),
    ).fetchall()
    return [word for (word,) in rows if word in extract(word)]


def active(db, chat: int) -> dict:
    row = db.execute(
        "SELECT entries FROM glossary_versions WHERE chat_id=%s AND active", (chat,)
    ).fetchone()
    return row[0] if row else {}


def update(chat: int, *, force=False, rollback=None) -> str:
    if chat >= 0:
        raise ValueError("Group required")
    month = datetime.now(UTC).date().replace(day=1)
    with connect() as db:
        if not db.execute("SELECT pg_try_advisory_lock(%s::bigint)", (chat,)).fetchone()[0]:
            return "busy"
        if rollback is not None:
            with db.transaction():
                if (
                    rollback
                    and not db.execute(
                        "SELECT 1 FROM glossary_versions WHERE chat_id=%s AND version=%s FOR UPDATE",
                        (chat, rollback),
                    ).fetchone()
                ):
                    raise ValueError("Unknown version")
                db.execute("UPDATE glossary_versions SET active=false WHERE chat_id=%s", (chat,))
                db.execute(
                    "UPDATE glossary_versions SET active=true WHERE chat_id=%s AND version=%s",
                    (chat, rollback),
                )
            return "restored"
        if (
            not force
            and db.execute(
                "SELECT 1 FROM glossary_runs WHERE chat_id=%s AND last_run>=%s", (chat, month)
            ).fetchone()
        ):
            return "already checked"
        if not db.execute(
            "SELECT 1 FROM sources WHERE chat_id=%s AND search_enabled", (chat,)
        ).fetchone():
            return "disabled"
        scan(db, chat)
        current = active(db, chat)
        pool = candidates(db, chat, current)
        words = [word for word in pool if clean(word).masked == word][:16]
        proposed = current
        if words:
            records = propose(words, setting("SUBQ_API_KEY"))
            proposed = validate(records, words, current)
            regression(current, proposed)
        with db.transaction():
            if proposed != current:
                # The API call runs outside any transaction. Recheck support under lock.
                db.execute("LOCK TABLE glossary_scans IN SHARE MODE")
                if (
                    not db.execute(
                        "SELECT 1 FROM sources WHERE chat_id=%s AND search_enabled FOR SHARE",
                        (chat,),
                    ).fetchone()
                    or active(db, chat) != current
                    or candidates(db, chat, current) != pool
                ):
                    raise ValueError("Source changed during update")
                db.execute(
                    "UPDATE glossary_versions SET active=false WHERE chat_id=%s AND active", (chat,)
                )
                db.execute(
                    "INSERT INTO glossary_versions(chat_id,entries) VALUES (%s,%s)",
                    (chat, json.dumps(proposed)),
                )
            db.execute(
                """INSERT INTO glossary_runs VALUES (%s,%s) ON CONFLICT(chat_id)
                          DO UPDATE SET last_run=excluded.last_run""",
                (chat, month),
            )
        return f"candidates={len(words)} added={len(proposed) - len(current)}"


def schedule(chat: int) -> None:
    while True:
        try:
            print("Glossary", update(chat), flush=True)
        except Exception as error:
            print("Glossary skipped", type(error).__name__, flush=True)
        time.sleep(86400)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rollback", type=int, help="Version to restore, 0 for seed")
    args = parser.parse_args()
    try:
        print(update(group_id(), force=True, rollback=args.rollback))
    except Exception as error:
        raise SystemExit("Glossary failed: " + type(error).__name__) from None
