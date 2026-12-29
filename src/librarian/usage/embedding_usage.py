"""Track the token budget shared by the local embedding commands."""

import math
import sqlite3
import time
from contextlib import closing, contextmanager

from src.librarian.settings import DATA_DIR, ROOT, setting
from src.librarian.usage.budget_alerts import warn

LEDGER = DATA_DIR / ".voyage-usage.sqlite3"
if (ROOT / LEDGER.name).exists():
    LEDGER = ROOT / LEDGER.name
DEFAULT_LIMIT = "10000000"
# Reserve the model's full context per input until Voyage reports actual usage.
TOKENS_PER_INPUT = 33_000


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
                    (TOKENS_PER_INPUT,),
                )
            # A killed worker cannot release its reservation. Late settlement is still possible.
            db.execute(
                """UPDATE requests SET state='unknown'
                          WHERE state='pending' AND created_at < ?""",
                (time.time() - 300,),
            )
            yield db
    except (ValueError, sqlite3.Error, OSError) as error:
        raise BudgetError("Could not check the local Voyage token budget.") from error


def counted(db):
    return db.execute("SELECT COALESCE(SUM(tokens),0) FROM requests").fetchone()[0]


def reserve(input_count, input_type="query"):
    if type(input_count) is not int or input_count <= 0:
        raise BudgetError("Expected a positive input count")
    with ledger() as db:
        used, cap = counted(db), limit()
        reserved = input_count * TOKENS_PER_INPUT
        if reserved > cap - used:
            raise BudgetError(
                f"Voyage token budget blocked request: {used:,} counted, "
                f"{reserved:,} needed for reservation, {cap:,} limit."
            )
        check_window(db, input_type)
        row = db.execute(
            """INSERT INTO requests(tokens,state,created_at,held)
                            VALUES (?,'pending',?,?)""",
            (reserved, int(time.time()), reserved),
        )
        warn(db, "Voyage", used + reserved, cap)
        return row.lastrowid


def mark_unknown(request_id):
    with ledger() as db:
        db.execute(
            "UPDATE requests SET state='unknown' WHERE rowid=? AND state='pending'", (request_id,)
        )


def record_usage(request_id, tokens, *, retry_after=0):
    if type(tokens) is not int or tokens < 0:
        mark_unknown(request_id)
        raise BudgetError("Voyage did not report valid usage; reservation retained.")
    with ledger() as db:
        state = "rejected" if retry_after else "confirmed"
        updated = db.execute(
            """UPDATE requests SET tokens=?, state=?
                                WHERE rowid=? AND state IN ('pending','unknown')""",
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
        totals = dict(db.execute("SELECT state, SUM(tokens) FROM requests GROUP BY state"))
        used, cap = counted(db), limit()
    confirmed = totals.get("confirmed", 0)
    historical = totals.get("legacy", 0)
    print(
        f"Voyage | подтверждено после обновления {confirmed:,}, старые записи без признаков резерва {historical:,}"
    )
    print(
        f"Активные резервы {totals.get('pending', 0):,}, неизвестный результат {totals.get('unknown', 0):,}, "
        f"возможные старые резервы {totals.get('legacy_unknown', 0):,}"
    )
    print(f"Учтено с резервами {used:,}, лимит {cap:,}, доступно {max(0, cap - used):,}")
    if dashboard is not None:
        print(
            f"Кабинет Voyage {dashboard:,}, разница с оценкой без резервов {dashboard - confirmed - historical:+,}"
        )
        print(
            "Сравнение за весь срок счётчика. Проверьте проект и период. Лимит и суммы не изменены."
        )
