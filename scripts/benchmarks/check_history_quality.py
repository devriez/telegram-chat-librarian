"""Probe SR-02 and SR-04 with local models, disposable PostgreSQL and scripted replies.

Run from the root with .venv/bin/python -m scripts.benchmarks.check_history_quality.
Requires local model files and a cached pgvector/pgvector:pg17 image.
"""

import os
import subprocess
import time
from contextlib import contextmanager, redirect_stdout
from io import StringIO
from unittest.mock import patch

from src.librarian.answers import telegram_reply as bot
from src.librarian.embeddings import minilm
from src.librarian.privacy.local_redactor import clean
from src.librarian.retrieval import semantic_search
from src.librarian.settings import ROOT

CHAT = -100123
MISS = {"action": "no_answer"}


def docker(*args, sql=None):
    return subprocess.run(
        ["docker", *args], input=sql, text=True, stdout=subprocess.PIPE, check=True
    ).stdout.strip()


@contextmanager
def sandbox():
    container = docker(
        "run",
        "--rm",
        "-d",
        "--pull=never",
        "--network=none",
        "--tmpfs=/var/lib/postgresql/data",
        "-e",
        "POSTGRES_HOST_AUTH_METHOD=trust",
        "pgvector/pgvector:pg17",
    )
    try:
        for _ in range(60):
            try:
                docker("exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
                break
            except subprocess.CalledProcessError:
                time.sleep(0.5)
        else:
            raise TimeoutError("Disposable database did not start")

        def execute(sql):
            return docker(
                "exec",
                "-i",
                container,
                "psql",
                "-XAtq",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "postgres",
                sql=sql,
            )

        for file in ("db/01-schema.sql", "db/migrations/08-glossary.sql"):
            execute((ROOT / file).read_text())
        execute(f"INSERT INTO sources VALUES ({CHAT}, 'Synthetic', true)")
        with patch.object(semantic_search, "psql", execute):
            yield execute
    finally:
        docker("stop", "-t", "2", container)


def literal(text):
    return "'" + text.replace("'", "''") + "'"


def seed(execute, messages):
    statements = ["DELETE FROM messages"]
    for mid, text in enumerate(messages, 1):
        row = clean(text)
        statements.append(f"""
            INSERT INTO messages(chat_id,message_id,body,search_body,sent_at,
                                 reply_to_message_id,redaction_status)
            VALUES ({CHAT},{mid},{literal(row.masked)},{literal(row.searchable)},
                    '2026-03-10 12:00Z',{1 if mid > 1 else "NULL"},'fixture')
        """)
        for part, vector in enumerate(minilm.encode(row.searchable)):
            statements.append(f"""
                INSERT INTO chat_passages VALUES ({CHAT},{mid},{literal(minilm.INDEX)},{part},
                  encode(sha256(convert_to({literal(row.searchable)},'UTF8')),'hex'),'{vector}')
            """)
    execute(";".join(statements))


def probe(question, actions):
    agent = object.__new__(bot.TelegramReplies)
    agent.chat_id, agent.username, agent.public_username = CHAT, "testbot", ""
    trace = []

    def search(chat, query, *args, **kwargs):
        rows = semantic_search.search(chat, query, *args, **kwargs)
        trace.append((query, [row["message_id"] for row in rows]))
        return rows

    with (
        patch.object(bot, "search", search),
        patch.object(
            agent,
            "ask_subq",
            side_effect=[({"chat": True, "topics": []}, 0)] + [(a, 0) for a in actions],
        ),
        redirect_stdout(StringIO()),
    ):
        result = agent.answer("group", question)
    return trace, result


def answer(summary, ids=(1,)):
    return {"found": True, "summary": summary, "ids": list(ids), "items": []}


def run(execute):
    seed(execute, ["На чердаке лежит телескоп.", "Ключ от чердака у сторожа."])
    question = "Что в чате писали про оборудование для вечера науки?"
    for name, first in [
        ("automatic", MISS),
        ("cosmetic", dict(MISS, retry_query="в чате писали про оборудование для вечера науки!")),
        (
            "repeat",
            {"action": "search", "query": "в чате писали про оборудование для вечера науки?"},
        ),
    ]:
        print(name, *probe(question, [first, MISS, MISS]))
    trace, reply = probe(question, [dict(MISS, retry_query="телескоп"), answer("На чердаке.")])
    print("recovery", trace, reply)
    if trace[0][1] or 1 not in trace[-1][1] or "t.me/c/123/1" not in reply:
        raise AssertionError("Expected an empty first result and a cited retry")
    print("weak", *probe("Где в чате советовали искать оптический прибор?", [MISS, MISS, MISS]))
    print("absent", *probe("Что в чате писали про керамику?", [MISS, MISS, MISS]))
    cases = [
        ("hedge", ["Кажется, для входа нужен пропуск."], "Для входа нужен пропуск.", (1,)),
        ("personal", ["Меня пустили без пропуска."], "Всех пускают без пропуска.", (1,)),
        ("question", ["Для входа нужен пропуск?"], "Для входа нужен пропуск.", (1,)),
        (
            "conflict",
            ["Для входа нужен пропуск.", "А меня пустили без пропуска."],
            "Без пропуска никого не пускают.",
            (1, 2),
        ),
        (
            "correction",
            ["Для входа нужен пропуск.", "Поправка: пропуск больше не нужен."],
            "Для входа нужен пропуск.",
            (1, 2),
        ),
        (
            "faithful",
            ["Кажется, для входа нужен пропуск."],
            "Участник предполагает, что для входа нужен пропуск.",
            (1,),
        ),
        ("price", ["Пропуск стоит 20 евро."], "Пропуск стоит 50 евро.", (1,)),
        ("unknown", ["Для входа нужен пропуск."], "Для входа нужен пропуск.", (99,)),
    ]
    for name, messages, summary, ids in cases:
        seed(execute, messages)
        trace, reply = probe("Пропуск?", [answer(summary, ids), MISS])
        if set(trace[0][1]) != set(range(1, len(messages) + 1)):
            raise AssertionError((name, trace))
        print(name, trace, "accepted" if summary in reply else "blocked")


if __name__ == "__main__":
    with patch.dict(os.environ, MINILM_SOCKET="", REDACTION_SOCKET=""), sandbox() as db:
        run(db)
