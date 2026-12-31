"""Anonymous UTC group counters. Run python -m src.librarian.usage.daily locally."""

import json
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from math import ceil
from pathlib import Path
from threading import Lock

from src.librarian.privacy.withdrawals import author_digest
from src.librarian.settings import DATA_DIR
from src.librarian.usage.subq_usage import UNIT, QuestionUsage

PATH = DATA_DIR / "daily.sqlite3"
OUTCOMES = {
    "answered",
    "missing",
    "suppressed",
    "delivery",
    "deadline",
    "worker",
    "unavailable",
    "masking",
    "validation",
    "budget",
    "transport",
    "timeout",
    "attempts",
    "search",
}


def today() -> str:
    return datetime.now(UTC).date().isoformat()


@dataclass
class Sample:
    daily: "Daily"
    day: str
    finished: bool = False

    def charge(self, usage: QuestionUsage) -> None:
        # The provider can report usage after a local timeout.
        self.daily.record(self.day, cost=usage.cost, unknown=usage.pending, retries=usage.retries)

    def abort(self) -> None:
        if not self.finished:
            self.finish("worker", 0, 0)

    def finish(self, outcome: str, queue: float, total: float) -> None:
        if self.finished:
            return
        self.finished = True
        with self.daily.lock:
            self.daily.active -= 1
        self.daily.record(
            self.day,
            completed=1,
            total_ms=round(total * 1000),
            **{
                outcome if outcome in OUTCOMES else "worker": 1,
                f"queue:{ceil(queue)}": 1,
                f"total:{ceil(total)}": 1,
            },
        )


class Daily:
    """One collector per installation. Only numeric aggregates reach disk."""

    def __init__(self, secret: bytes, chat_id: int, *, preview: bool = False, path: Path = PATH):
        self.secret = secret
        self.chat_id = chat_id
        self.mode = "preview" if preview else "group"
        self.path = path
        self.lock = Lock()
        self.active = 0
        self.day = ""
        self.authors = Counter()
        self.pending = {}
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="daily")

    def start(self, user: int) -> Sample:
        # Starts and withdrawals are serialized by the collector. Keep only the
        # current day's counts in memory. A restart begins a new counting session.
        day = today()
        if self.day != day:
            self.authors.clear()
            self.day = day
            self.record(day, sessions=1)
        key = author_digest(self.secret, self.chat_id, user)
        self.authors[key] += 1
        count = self.authors[key]
        with self.lock:
            self.active += 1
            peak = self.active
        # Cumulative thresholds avoid persisting a sender key or an event stream.
        threshold = {1: "senders", 2: "two_plus", 6: "six_plus", 11: "eleven_plus", 31: "over_30"}
        extra = {threshold[count]: 1} if count in threshold else {}
        self.record(day, accepted=1, peak=peak, **extra)
        return Sample(self, day)

    def forget(self, key: str) -> None:
        self.authors.pop(key, None)

    def busy(self) -> None:
        self.record(today(), busy=1)

    def record(self, day: str, **counts: int) -> None:
        # Coalesce bursts while a write is in flight so the poller never waits on SQLite.
        with self.lock:
            if day not in self.pending:
                self.pending[day] = Counter()
                self.writer.submit(self._flush, day)
            bucket = self.pending[day]
            bucket["peak"] = max(bucket["peak"], counts.pop("peak", 0))
            bucket.update(counts)

    def _flush(self, day: str) -> None:
        with self.lock:
            counts = self.pending.pop(day)
        try:
            with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS daily(
                    day TEXT, mode TEXT, name TEXT, value INTEGER,
                    PRIMARY KEY(day,mode,name))""")
                db.executemany(
                    """INSERT INTO daily VALUES(?,?,?,?)
                    ON CONFLICT(day,mode,name) DO UPDATE SET value=
                    CASE WHEN name='peak' THEN max(value,excluded.value)
                    ELSE value+excluded.value END""",
                    [(day, self.mode, name, n) for name, n in counts.items()],
                )
        except sqlite3.Error:
            print("Daily statistics unavailable.", flush=True)


def percentile(counts: Counter, label: str, percent: int) -> int | None:
    remaining = ceil(counts["completed"] * percent / 100)
    for seconds, samples in sorted(
        (int(k.split(":")[1]), v) for k, v in counts.items() if k.startswith(label + ":")
    ):
        remaining -= samples
        if remaining <= 0:
            return seconds
    return None


def report(path: Path = PATH) -> list[dict]:
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        days = {}
        for day, mode, name, value in db.execute("SELECT * FROM daily ORDER BY day, mode"):
            days.setdefault((day, mode), Counter())[name] = value
    rows = []
    for (day, mode), counts in days.items():
        usd = counts["cost"] / UNIT
        n = counts["completed"]
        rows.append(
            dict(
                utc=day,
                mode=mode,
                **{
                    k: v
                    for k, v in counts.items()
                    if ":" not in k and k not in ("cost", "total_ms")
                },
                usd=usd,
                usd_per_accepted=usd / counts["accepted"] if counts["accepted"] else None,
                mean_seconds=counts["total_ms"] / 1000 / n if n else None,
                **{
                    f"{label}_p{p}_seconds_upper": percentile(counts, label, p)
                    for label in ("queue", "total")
                    for p in (50, 95)
                },
            )
        )
    return rows


if __name__ == "__main__":
    print(json.dumps(report(), indent=2, sort_keys=True))
