"""Local spending guard and anonymous counters. Run python -m src.librarian.usage.subq_usage to report."""

import sqlite3
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal

from src.librarian.settings import DATA_DIR, setting
from src.librarian.usage.budget_alerts import warn

LEDGER = DATA_DIR / "subq.sqlite3"
# Savant, https://subq.ai/pricing (2026-12-21). Integer units of $0.00000001.
UNIT = 100_000_000
INPUT, CACHED, OUTPUT = 10, 1, 50


@dataclass
class QuestionUsage:
    tokens: int = 0
    cost: int = 0
    pending: int = 0
    reason: str = ""
    retries: int = 0


current_question: ContextVar[QuestionUsage | None] = ContextVar("current_question", default=None)


def failure(reason: str) -> None:
    if usage := current_question.get():
        usage.reason = reason


def retry() -> None:
    if usage := current_question.get():
        usage.retries += 1


def limit():
    value = Decimal(setting("SUBQ_BUDGET_USD", "13"))
    if not value.is_finite() or value < 0:
        raise ValueError("Invalid SUBQ_BUDGET_USD")
    return int(value * UNIT)


@contextmanager
def ledger():
    LEDGER.parent.mkdir(mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(LEDGER, timeout=2)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS totals (
            scope TEXT PRIMARY KEY, calls INTEGER DEFAULT 0, pending INTEGER DEFAULT 0,
            reserved INTEGER DEFAULT 0, cost INTEGER DEFAULT 0, prompt INTEGER DEFAULT 0,
            cached INTEGER DEFAULT 0, generated INTEGER DEFAULT 0, reasoning INTEGER DEFAULT 0,
            questions INTEGER DEFAULT 0, errors INTEGER DEFAULT 0, missing INTEGER DEFAULT 0,
            seconds REAL DEFAULT 0)""")
        db.execute("INSERT OR IGNORE INTO totals(scope) VALUES ('bot'), ('test')")
        yield db


def reserve(scope, size, maximum):
    # Overestimate prompt tokens by using request bytes plus message framing.
    amount = (size + 256) * INPUT + maximum * OUTPUT
    with ledger() as db:
        if scope.startswith("glossary-"):
            cap = Decimal(setting("GLOSSARY_BUDGET_USD", "0.10"))
            db.execute("INSERT OR IGNORE INTO totals(scope) VALUES (?)", (scope,))
            spent = db.execute(
                "SELECT cost+reserved FROM totals WHERE scope=?", (scope,)
            ).fetchone()[0]
            if not cap.is_finite() or spent + amount > int(cap * UNIT):
                raise OSError("Monthly glossary budget exhausted")
        used = db.execute("SELECT SUM(cost+reserved) FROM totals").fetchone()[0]
        if used + amount > limit():
            raise OSError("Local SubQ budget exhausted")
        db.execute(
            """UPDATE totals SET calls=calls+1, pending=pending+1,
                      reserved=reserved+? WHERE scope=?""",
            (amount, scope),
        )
        warn(db, "SubQ", used + amount, limit())
    if scope == "bot" and (question_usage := current_question.get()):
        question_usage.pending += 1
    return amount


def settle(scope, amount, usage):
    prompt = usage.get("prompt_tokens")
    generated = usage.get("completion_tokens")
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
    reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
    if not all(type(n) is int and n >= 0 for n in (prompt, generated, cached, reasoning)):
        return  # Keep reservation for unreported usage, including transport errors.
    cached = min(cached, prompt)
    cost = (prompt - cached) * INPUT + cached * CACHED + generated * OUTPUT
    with ledger() as db:
        db.execute(
            """UPDATE totals SET pending=pending-1, reserved=reserved-?, cost=cost+?,
                      prompt=prompt+?, cached=cached+?, generated=generated+?,
                      reasoning=reasoning+? WHERE scope=?""",
            (amount, cost, prompt, cached, generated, reasoning, scope),
        )
        warn(db, "SubQ", db.execute("SELECT SUM(cost+reserved) FROM totals").fetchone()[0], limit())
    if scope == "bot" and (question_usage := current_question.get()):
        question_usage.tokens += prompt + generated
        question_usage.cost += cost
        question_usage.pending -= 1


def question(seconds, failed, missing):
    with ledger() as db:
        db.execute(
            """UPDATE totals SET questions=questions+1, seconds=seconds+?,
                      errors=errors+?, missing=missing+? WHERE scope='bot'""",
            (seconds, failed, missing),
        )


def report():
    with ledger() as db:
        rows = db.execute("SELECT * FROM totals ORDER BY scope").fetchall()
    remaining = max(0, limit() - sum(r["cost"] + r["reserved"] for r in rows))
    print(
        f"Локальный лимит ${limit() / UNIT:.4f}, доступно с учётом резерва ${remaining / UNIT:.6f}"
    )
    for r in rows:
        print(
            f"{r['scope']}: обращений {r['calls']}, без данных о расходе {r['pending']}, "
            f"оценка ${r['cost'] / UNIT:.6f}, резерв ${r['reserved'] / UNIT:.6f}"
        )
        print(
            f"  Вход {r['prompt']} (кэш {r['cached']}), выход {r['generated']} "
            f"(рассуждения {r['reasoning']})"
        )
    r = rows[0]
    n = r["questions"]
    if n:
        print(
            f"Вопросов {n}, без сведений {r['missing']}, технических ошибок {r['errors']} "
            f"({r['errors'] / n:.1%}), среднее время {r['seconds'] / n:.2f} с"
        )
        spent = r["cost"] + r["reserved"]
        print(
            f"На вопрос в среднем {((r['prompt'] + r['generated']) / n):.0f} известных токенов, "
            f"${r['cost'] / UNIT / n:.6f} без резерва"
        )
        if spent:
            print(
                f"При таком расходе с резервом осталось примерно {remaining * n // spent} вопросов."
            )


if __name__ == "__main__":
    report()
