"""Resumable, single-writer MiniLM import into a dedicated offline database."""

import argparse
import hashlib
import hmac
import json
import math
import signal
import time
from pathlib import Path
from threading import Event

from scripts.archive.import_archive import INSERT, prepare, read_export, select_rows
from src.librarian.embeddings import minilm
from src.librarian.privacy.withdrawals import allowed, ledger, permits, reconcile
from src.librarian.settings import DATA_DIR, ROOT
from src.librarian.storage.database import connect


def load(directory: Path, chat: int, secret: bytes) -> tuple[list, str]:
    if len(secret) != 32 or chat >= 0:
        raise ValueError("Invalid archive configuration")
    report, rows = read_export(directory / "result.json", chat)
    selected = select_rows(directory / "selection.json", report["sha256"], chat, rows)
    # Bind the checkpoint to the canonical order, author key and entire model pipeline.
    scope = ["v1", chat, report["sha256"], minilm.INDEX, [r["message_id"] for r in selected]]
    return selected, hmac.digest(secret, json.dumps(scope).encode(), "sha256").hex()


def initialize(db, chat: int, fingerprint: str, total: int) -> int:
    if not db.execute("SELECT pg_try_advisory_lock(%s::bigint)", (chat,)).fetchone()[0]:
        raise RuntimeError("Archive busy")
    with db.transaction():
        db.execute((ROOT / "db/migrations/10-archive.sql").read_text())
        db.execute(
            "INSERT INTO sources(chat_id,title,search_enabled) VALUES (%s,%s,false) "
            "ON CONFLICT DO NOTHING",
            (chat, str(chat)),
        )
        require_disabled(db, chat)
        db.execute(
            "INSERT INTO archive_jobs(chat_id,fingerprint,total) VALUES (%s,%s,%s) "
            "ON CONFLICT DO NOTHING",
            (chat, fingerprint, total),
        )
        stored = db.execute(
            "SELECT processed-excluded,processed FROM archive_jobs WHERE chat_id=%s AND fingerprint=%s AND total=%s",
            (chat, fingerprint, total),
        ).fetchone()
        if not stored:
            raise ValueError("Archive scope changed")
        retained, processed = stored
        count = db.execute("SELECT count(*) FROM messages WHERE chat_id=%s", (chat,)).fetchone()[0]
        if count != retained:
            raise ValueError("Staging database changed")
    return processed


def require_disabled(db, chat: int):
    if db.execute(
        "SELECT search_enabled FROM sources WHERE chat_id=%s FOR UPDATE", (chat,)
    ).fetchone() != (False,):
        raise ValueError("Requires disabled source")


def encode_batch(batch: list, secret: bytes, stop: Event):
    rows, passages = [], []
    for item in batch:
        if stop.is_set():
            break
        row = prepare(item, secret)
        rows.append(row)
        text = row["search_body"]
        if text:
            digest = hashlib.sha256(text.encode()).hexdigest()
            for part, vector in enumerate(minilm.encode(text)):
                passages.append(
                    (
                        row["chat_id"],
                        row["message_id"],
                        minilm.INDEX,
                        part,
                        digest,
                        json.dumps(vector, allow_nan=False),
                    )
                )
    return rows, passages


def commit_batch(
    db, chat: int, fingerprint: str, offset: int, rows: list, passages: list, skipped: int = 0
):
    with db.transaction(), db.cursor() as cur:
        require_disabled(db, chat)
        # Never replace an existing message, even if an external writer raced the job.
        if rows:
            cur.executemany(INSERT, rows)
        if passages:
            cur.executemany(
                "INSERT INTO chat_passages(chat_id,message_id,model,part,text_hash,embedding) "
                "VALUES (%s,%s,%s,%s,%s,%s::vector)",
                passages,
            )
        cur.execute(
            """UPDATE archive_jobs SET processed=processed+%s,excluded=excluded+%s, indexed=indexed+%s,
                    passages=passages+%s,updated_at=clock_timestamp()
                    WHERE chat_id=%s AND fingerprint=%s AND processed=%s""",
            (
                len(rows) + skipped,
                skipped,
                sum(r["status"] == "clean" for r in rows),
                len(passages),
                chat,
                fingerprint,
                offset,
            ),
        )
        if cur.rowcount != 1:
            raise RuntimeError("Checkpoint changed")


def progress(db, chat: int, active: bool, rate: float = 0) -> dict:
    row = db.execute(
        "SELECT total,processed,indexed,passages,updated_at,excluded FROM archive_jobs WHERE chat_id=%s",
        (chat,),
    ).fetchone()
    if not row:
        return {"state": "not_started"}
    total, done, indexed, passages, updated, excluded = row
    state = "completed" if done == total else ("running" if active else "stopped")
    return dict(
        state=state,
        total=total,
        processed=done,
        indexed=indexed,
        empty=done - indexed - excluded,
        excluded=excluded,
        passages=passages,
        percent=round(100 * done / total, 2),
        updated_at=updated.isoformat(),
        eta_seconds=math.ceil((total - done) / rate) if rate else None,
    )


def run(db, directory: Path, chat: int, batch: int, delay: float, stop: Event):
    if not 1 <= batch <= 64 or not 0 <= delay <= 3600:
        raise ValueError("Invalid throttle")
    secret = (DATA_DIR / "author.secret").read_bytes()
    selected, fingerprint = load(directory, chat, secret)
    with ledger(DATA_DIR, chat, secret) as cuts:
        offset = start = initialize(db, chat, fingerprint, len(selected))
        reconcile(db, chat, cuts)
        applied = cuts
    began = last = time.monotonic()
    print(json.dumps(progress(db, chat, True)), flush=True)
    while offset < len(selected) and not stop.is_set():
        items = selected[offset : offset + batch]
        with ledger(DATA_DIR, chat, secret) as cuts:
            eligible = [r for r in items if allowed(r, cuts, secret)]
        rows, passages = encode_batch(eligible, secret, stop)
        if stop.is_set():
            break
        with ledger(DATA_DIR, chat, secret) as latest:
            if latest != applied:
                reconcile(db, chat, latest)
                applied = latest
            if latest != cuts:
                rows = [r for r in rows if permits(latest, r["author_key"], r["sent_at"])]
                keep = {r["message_id"] for r in rows}
                passages = [v for v in passages if v[1] in keep]
            commit_batch(db, chat, fingerprint, offset, rows, passages, len(items) - len(rows))
        offset += len(items)
        now = time.monotonic()
        if now - last >= 30 or offset == len(selected):
            print(
                json.dumps(progress(db, chat, True, (offset - start) / max(now - began, 0.001))),
                flush=True,
            )
            last = now
        if offset < len(selected):
            stop.wait(delay)
    if stop.is_set():
        print(json.dumps(progress(db, chat, False)), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["run", "status", "watch", "sync"])
    parser.add_argument("--chat-id", type=int, required=True)
    parser.add_argument("--directory", type=Path, default=Path("/input"))
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--delay", type=float, default=1)
    args = parser.parse_args()
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    try:
        with connect() as db:
            if args.action == "run":
                run(db, args.directory, args.chat_id, args.batch, args.delay, stop)
            elif args.action in {"watch", "sync"}:
                secret = (DATA_DIR / "author.secret").read_bytes()
                db.execute((ROOT / "db/migrations/10-archive.sql").read_text())
                previous = None
                while not stop.is_set():
                    with ledger(DATA_DIR, args.chat_id, secret) as cuts:
                        if cuts != previous:
                            reconcile(db, args.chat_id, cuts)
                            previous = cuts
                    if args.action == "sync" or stop.wait(10):
                        break
            elif db.execute("SELECT to_regclass('archive_jobs')").fetchone()[0]:
                active = not db.execute(
                    "SELECT pg_try_advisory_xact_lock_shared(%s::bigint)", (args.chat_id,)
                ).fetchone()[0]
                print(json.dumps(progress(db, args.chat_id, active)))
            else:
                print(json.dumps({"state": "not_started"}))
    except Exception as error:
        raise SystemExit(
            f"Archive stopped ({type(error).__name__}). Check inputs and last checkpoint."
        ) from None


if __name__ == "__main__":
    main()
