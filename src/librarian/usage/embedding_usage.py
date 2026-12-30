"""Track the token budget shared by the local embedding commands."""

import fcntl
import math
import sqlite3
import time
from contextlib import closing, contextmanager

from src.librarian.settings import DATA_DIR, ROOT, setting
from src.librarian.usage.budget_alerts import voyage_total, warn

LEDGER = DATA_DIR / ".voyage-usage.sqlite3"
if (ROOT / LEDGER.name).exists():
    LEDGER = ROOT / LEDGER.name
DEFAULT_LIMIT = "10000000"
# Only used to flag possible holds in the original one-column ledger.
LEGACY_HOLD = 33_000


class EmbeddingError(RuntimeError):
    """The embedding request could not be completed."""


class BudgetError(EmbeddingError):
    """The local budget is exhausted or could not be checked."""


class RateLimited(EmbeddingError):
    def __init__(self, seconds, reason):
        self.seconds = max(1, math.ceil(seconds))
        super().__init__(reason)


def check_window(db, input_type):
    """Called under BEGIN IMMEDIATE so concurrent processes share a rolling minute."""
    rpm = int(setting("VOYAGE_RPM", "3"))
    if rpm < 1:
        raise BudgetError("VOYAGE_RPM must be positive.")
    db.execute("CREATE TABLE IF NOT EXISTS voyage_window (sent REAL, kind TEXT, retry_at REAL)")
    now = time.time()
    db.execute("DELETE FROM voyage_window WHERE sent <= ? AND retry_at <= ?", (now - 60, now))
    count, oldest, retry_at, documents = db.execute("""
        SELECT count(*), min(sent), max(retry_at), count(*) FILTER (WHERE kind='document')
        FROM voyage_window
    """).fetchone()
    if retry_at and retry_at > now:
        raise RateLimited(retry_at - now, "Voyage HTTP 429 cooldown")
    if count >= rpm:
        raise RateLimited(oldest + 60 - now, "Local Voyage RPM limit")
    if input_type == "document" and documents >= max(1, rpm // 2):
        first = db.execute("SELECT min(sent) FROM voyage_window WHERE kind='document'").fetchone()[
            0
        ]
        raise RateLimited(first + 60 - now, "Background Voyage RPM limit")
    db.execute("INSERT INTO voyage_window VALUES (?, ?, 0)", (now, input_type))


def limit():
    return int(setting("VOYAGE_TOKEN_LIMIT", DEFAULT_LIMIT))


@contextmanager
def ledger():
    try:
        LEDGER.parent.mkdir(mode=0o700, exist_ok=True)
        with closing(sqlite3.connect(LEDGER)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS requests (tokens INTEGER NOT NULL)")
            columns = {r[1] for r in db.execute("PRAGMA table_info(requests)")}
            if "state" not in columns:
                # The original rows have neither timestamps nor evidence of settlement.
                db.execute("ALTER TABLE requests ADD COLUMN state TEXT NOT NULL DEFAULT 'legacy'")
                db.execute("ALTER TABLE requests ADD COLUMN created_at INTEGER")
                db.execute("ALTER TABLE requests ADD COLUMN held INTEGER")
                db.execute(
                    """UPDATE requests SET state='legacy_unknown'
                              WHERE tokens>0 AND tokens % ? = 0""",
                    (LEGACY_HOLD,),
                )
            yield db
    except (ValueError, sqlite3.Error, OSError) as error:
        raise BudgetError("Could not check the local Voyage token budget.") from error


def counted(db):
    return voyage_total(db)


@contextmanager
def request_slot(input_type: str):
    """Serialize a paid call through settlement without locking SQLite during I/O."""
    try:
        LEDGER.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = LEDGER.with_name(LEDGER.name + ".lock").open("a")
    except OSError as error:
        raise BudgetError("Could not open the Voyage lock.") from error
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
        except OSError as error:
            raise BudgetError("Could not lock the Voyage ledger.") from error
        with ledger() as db:
            used, cap = counted(db), limit()
            if used >= cap:
                raise BudgetError(f"Voyage budget exhausted: {used:,} used, {cap:,} limit.")
            check_window(db, input_type)
            # A crash leaves a zero-cost unreported attempt, never a token hold.
            row = db.execute(
                "INSERT INTO requests(tokens,state,created_at) VALUES (0,'unreported',?)",
                (int(time.time()),),
            )
        try:
            yield row.lastrowid
        finally:
            # Wake the host after settlement, including attempts with no reported usage.
            try:
                LEDGER.with_name(LEDGER.name + ".notify").touch()
            except OSError:
                print("WARNING Could not signal the Voyage budget monitor.", flush=True)


def record_usage(request_id: int, tokens: int, *, retry_after: int = 0):
    if type(tokens) is not int or not 0 <= tokens <= 2**63 - 1:
        raise BudgetError("Voyage did not report valid usage.")
    with ledger() as db:
        state = "rejected" if retry_after else "confirmed"
        updated = db.execute(
            """UPDATE requests SET tokens=?, state=?
               WHERE rowid=? AND state='unreported'""",
            (tokens, state, request_id),
        )
        if not updated.rowcount:
            raise BudgetError("Unknown or already settled Voyage request.")
        if retry_after:
            db.execute(
                "INSERT INTO voyage_window VALUES (?, 'pause', ?)",
                (time.time() - 60, time.time() + retry_after),
            )
        warn(db, "Voyage", counted(db), limit())


def report(dashboard=None):
    with ledger() as db:
        used, cap = counted(db), limit()
        missing = db.execute(
            """SELECT count(*) FROM requests
               WHERE state IN ('unreported','unknown','legacy_unknown','pending')"""
        ).fetchone()[0]
    print(f"Voyage | учтено {used:,}, лимит {cap:,}, доступно {max(0, cap - used):,}")
    print(f"Запросы без подтверждённого расхода, исключённые из суммы: {missing}")
    if dashboard is not None:
        print(f"Кабинет Voyage {dashboard:,}, разница с локальным расходом {dashboard - used:+,}")
        print("Сравните проект и период. Лимит и суммы не изменены.")
