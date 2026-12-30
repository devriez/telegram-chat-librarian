"""Rolling, advisory user activity alerts. Never store messages or Telegram IDs."""

import json
import socket
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from src.librarian.privacy.withdrawals import author_digest, state
from src.librarian.usage.subq_usage import QuestionUsage

DAY = 86400
# Stable receipt bits in SQLite, independent of delivery order.
THRESHOLDS = ((600, 10, 1), (DAY, 30, 2), (DAY, 100, 4))


Window = tuple[int, int, int, int, int]


def notify(path: Path, user: int, windows: list[Window]) -> None:
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(35)
        client.connect(str(path))
        client.sendall(json.dumps([user, windows]).encode() + b"\n")
        with client.makefile("rb") as stream:
            if stream.readline(16) != b"OK\n":
                raise OSError("Unconfirmed activity warning")


@dataclass
class Ticket:
    user: int
    key: str
    accepted: float
    row: int = 0


def cleanup(path: Path, cutoffs: dict) -> None:
    """Replay withdrawals on restart even when alerts have been switched off."""
    if not path.exists():
        return
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DELETE FROM activity WHERE accepted<=?", (time.time() - DAY,))
            for key in cutoffs:
                until, paused = state(cutoffs, key)
                db.execute(
                    "DELETE FROM activity WHERE author=? AND (? OR accepted<?)",
                    (key, paused, until + 1),
                )
    except sqlite3.Error:
        print("Activity cleanup failed.", flush=True)


def warnings(db: sqlite3.Connection, ticket: Ticket) -> tuple[int, list[Window]]:
    """Use acceptance order for totals even when answers finish out of order."""
    windows = {}
    flags = 0
    for seconds, threshold, mask in THRESHOLDS:
        if db.execute(
            "SELECT 1 FROM activity WHERE author=? AND accepted>? AND (alerts & ?) != 0 LIMIT 1",
            (ticket.key, ticket.accepted - seconds, mask),
        ).fetchone():
            continue
        count, tokens, cost, unknown = db.execute(
            """SELECT count(*),sum(tokens),sum(cost),sum(incomplete) FROM activity
               WHERE author=? AND accepted>? AND id<=?""",
            (ticket.key, ticket.accepted - seconds, ticket.row),
        ).fetchone()
        if count >= threshold:
            flags |= mask
            windows[seconds] = (seconds, count, tokens, cost, unknown)
    return flags, list(windows.values())


class Activity:
    """Serialize starts and completions outside the reply and budget workers."""

    def __init__(
        self, path: Path, secret: bytes, group: int, send: Callable[[int, list[Window]], None]
    ):
        self.path = path
        self.secret = secret
        self.group = group
        self.send = send
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="activity")

    def start(self, user: int) -> Ticket:
        ticket = Ticket(user, author_digest(self.secret, self.group, user), time.time())
        self.worker.submit(self._record, ticket, None)
        return ticket

    def finish(self, ticket: Ticket, usage: QuestionUsage) -> None:
        self.worker.submit(self._record, ticket, usage)

    def forget(self, key: str) -> None:
        self.worker.submit(cleanup, self.path, {key: {"until": 0, "paused": True}})

    def _record(self, ticket: Ticket, usage: QuestionUsage | None) -> None:
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                if usage is None:
                    db.execute("""CREATE TABLE IF NOT EXISTS activity (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, author TEXT, accepted REAL,
                        tokens INTEGER DEFAULT 0, cost INTEGER DEFAULT 0,
                        incomplete INTEGER DEFAULT 1, alerts INTEGER DEFAULT 0
                    )""")
                    db.execute("CREATE INDEX IF NOT EXISTS user_time ON activity(author,accepted)")
                    db.execute("CREATE INDEX IF NOT EXISTS expiry ON activity(accepted)")
                    db.execute("DELETE FROM activity WHERE accepted<=?", (ticket.accepted - DAY,))
                    ticket.row = db.execute(
                        "INSERT INTO activity(author,accepted) VALUES(?,?)",
                        (ticket.key, ticket.accepted),
                    ).lastrowid
                    return
                changed = db.execute(
                    "UPDATE activity SET tokens=?,cost=?,incomplete=? WHERE id=? AND author=?",
                    (usage.tokens, usage.cost, bool(usage.pending), ticket.row, ticket.key),
                )
                if not changed.rowcount:
                    return
                flags, windows = warnings(db, ticket)
        except sqlite3.Error:
            print("Activity statistics unavailable.", flush=True)
            return
        if windows:
            try:
                self.send(ticket.user, windows)
            except (OSError, ValueError, KeyError):
                print("Private activity alert delivery failed.", flush=True)
                return
            try:
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("UPDATE activity SET alerts=? WHERE id=?", (flags, ticket.row))
            except sqlite3.Error:
                print("Activity alert receipt unavailable.", flush=True)
