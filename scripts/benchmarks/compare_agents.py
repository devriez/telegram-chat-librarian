"""Compare group answer implementations on synthetic input. No Telegram or Voyage."""

import argparse
import importlib.util
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

from scripts.benchmarks import agent_cases, bc2_cases, bc_cases
from scripts.benchmarks.agent_cases import CHAT
from scripts.benchmarks.check_history_quality import literal, sandbox
from src.librarian import knowledge
from src.librarian.answers import telegram_reply as bot
from src.librarian.answers import universal_agent
from src.librarian.dialogue.dialogue import Exchange, Turn
from src.librarian.embeddings import minilm
from src.librarian.knowledge import routing
from src.librarian.privacy.local_redactor import clean
from src.librarian.retrieval import semantic_search
from src.librarian.settings import DATA_DIR, setting
from src.librarian.usage import subq_usage as usage

BASE = "25b2781b7b3c9676c21ec3ccfdb6d9fbda4522ab"
STATE = threading.local()
OUT = DATA_DIR / "agent-abc"


def baseline():
    """Load the three changed runtime modules at A's SHA, sharing unchanged dependencies."""

    def load(name, file):
        path = Path(directory) / Path(file).name
        path.write_bytes(subprocess.check_output(["git", "show", f"{BASE}:{file}"]))
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    # Only the historical files still import the flat module names.
    legacy = {
        "subq_usage": "src.librarian.usage.subq_usage",
        "database": "src.librarian.storage.database",
        "dialogue": "src.librarian.dialogue.dialogue",
        "evidence": "src.librarian.answers.evidence",
        "history_dates": "src.librarian.retrieval.history_dates",
        "knowledge": "src.librarian.knowledge",
        "local_redactor": "src.librarian.privacy.local_redactor",
        "redaction": "src.librarian.privacy.redaction",
        "reply_format": "src.librarian.answers.reply_format",
        "reply_protocol": "src.librarian.answers.reply_protocol",
        "semantic_search": "src.librarian.retrieval.semantic_search",
        "settings": "src.librarian.settings",
        "embedding_usage": "src.librarian.usage.embedding_usage",
        "glossary": "src.librarian.glossary",
        "knowledge.topics": "src.librarian.knowledge.topics",
    }
    aliases = {name: import_module(target) for name, target in legacy.items()}
    with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, aliases):
        old_chat = load("old_conversation", "conversation.py")
        old_route = load("old_routing", "knowledge/routing.py")
        with (
            patch.dict(sys.modules, conversation=old_chat),
            patch.object(knowledge, "routing", old_route),
        ):
            return load("old_reply", "telegram_reply.py")


def seed(execute, fixtures):
    statements = []
    for mid, text in enumerate(fixtures.MESSAGES, 1):
        row = clean(text)
        parent = fixtures.PARENTS.get(mid, "NULL")
        statements.append(f"""INSERT INTO messages(chat_id,message_id,body,search_body,sent_at,
            reply_to_message_id,redaction_status) VALUES ({CHAT},{mid},{literal(row.masked)},
            {literal(row.searchable)},'2026-03-10 12:00Z'::timestamptz+interval '{mid} minutes',
            {parent},'fixture')""")
        vector = minilm.encode(row.searchable)[0]
        statements.append(f"""INSERT INTO chat_passages VALUES ({CHAT},{mid},{literal(minilm.INDEX)},
            0,encode(sha256(convert_to({literal(row.searchable)},'UTF8')),'hex'),'{vector}')""")
    execute(";".join(statements))


def documents(ids, fixtures):
    return [
        dict(
            title=de,
            kind="guidance",
            body=f"Testdokument: {de}. Контрольное слово — {marker}.",
            checked_at="2026-12-28",
            url=f"https://example.invalid/topic/{tid}",
        )
        for tid, _, de, marker, _ in fixtures.PUBLIC
        if tid in ids
    ]


def track(fn, field):
    def call(*args, **kw):
        STATE.row[field] += 1
        result = fn(*args, **kw)
        hits = result if field == "searches" else [result]
        STATE.row["hits"].extend(r["message_id"] for r in hits if r)
        return result

    return call


def install(stack, old, fixtures):
    modules = [bot, universal_agent]
    routes = [routing]
    if old:
        modules.append(old)
        routes.append(old.routing)
    for module in modules:
        stack.enter_context(
            patch.object(module, "search", track(semantic_search.search, "searches"))
        )
        stack.enter_context(
            patch.object(module, "read_message", track(semantic_search.read_message, "reads"))
        )
    for module in routes:
        stack.enter_context(
            patch.object(module, "search_knowledge", lambda ids: documents(ids, fixtures))
        )
    # Count the public leg before A/B hand it to their internal thread pool.
    for module in routes:

        def retrieve(lookup, ids, fn=module.retrieve):
            if ids:
                STATE.row["topics"].append(ids)
                STATE.row["parallel"] = bool(lookup)
            return fn(lookup, ids)

        stack.enter_context(patch.object(module, "retrieve", retrieve))

    stack.enter_context(
        patch("src.librarian.embeddings.embeddings.request_vectors", side_effect=AssertionError)
    )
    reserve, settle = usage.reserve, usage.settle

    def charge(scope, size, maximum):
        amount = reserve(scope, size, maximum)
        STATE.row["calls"] += 1
        STATE.row["reserved"] += amount
        return amount

    def record(scope, amount, data):
        settle(scope, amount, data)
        if "prompt_tokens" in data and "completion_tokens" in data:
            inp, out = data["prompt_tokens"], data["completion_tokens"]
            cached = min(inp, (data.get("prompt_tokens_details") or {}).get("cached_tokens", 0))
            STATE.row["reserved"] -= amount
            STATE.row["input"] += inp
            STATE.row["output"] += out
            STATE.row["cached"] += cached
            STATE.row["cost"] += (
                (inp - cached) * usage.INPUT + cached * usage.CACHED + out * usage.OUTPUT
            )

    stack.enter_context(patch.object(usage, "reserve", charge))
    stack.enter_context(patch.object(usage, "settle", record))


def run_one(cls, variant, index, case, key):
    agent = object.__new__(cls)
    agent.chat_id, agent.username, agent.public_username = CHAT, "synthetic_bot", ""
    agent.knowledge_enabled = True
    agent.key, agent.usage_scope, agent.reasoning_effort = key, "test", "low"
    row = STATE.row = dict(
        variant=variant,
        index=index,
        group=case.group,
        topics=[],
        parallel=False,
        hits=[],
        calls=0,
        searches=0,
        reads=0,
        input=0,
        output=0,
        cached=0,
        cost=0,
        reserved=0,
    )
    if variant == "C":
        ask = agent.ask_subq

        def count_rewrite(policy, context, timeout):
            if any("error" in step and "ids" in step for step in context["steps"]):
                row["rewrite"] = True
            return ask(policy, context, timeout)

        agent.ask_subq = count_rewrite
    turn = Turn()
    if case.prior:
        q, a = (clean(t).masked for t in case.prior)
        turn = Turn((Exchange(q, a, q),), branch=(CHAT, -1, 0))
    start = time.monotonic()
    try:
        row["answer"] = agent.answer("group", case.question, turn=turn)
    except Exception as exc:
        row["error"] = type(exc).__name__
        row["answer"] = bot.UNAVAILABLE
    row["seconds"] = round(time.monotonic() - start, 3)
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--workers", type=int, default=9, choices=range(1, 13))
    parser.add_argument("--pilot", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--bc", action="store_true")
    mode.add_argument("--bc2", action="store_true")
    args = parser.parse_args()
    paired = args.bc or args.bc2
    fixtures = bc2_cases if args.bc2 else bc_cases if args.bc else agent_cases
    output = DATA_DIR / ("agent-bc2" if args.bc2 else "agent-bc") if paired else OUT
    output.mkdir(exist_ok=True, mode=0o700)
    key = bot.resolve_hermes_key(setting("SUBQ_API_KEY"), Path.home() / ".hermes" / ".env")
    if not key:
        raise SystemExit("Missing key")
    OUT.mkdir(exist_ok=True, mode=0o700)
    cap = OUT / "ceiling"
    with usage.ledger() as db:
        used = db.execute("SELECT SUM(cost+reserved) FROM totals").fetchone()[0]
        if not cap.exists():
            cap.write_text(str(used + usage.UNIT))
    ceiling = min(usage.limit(), int(cap.read_text()))
    old = None if paired else baseline()
    agents = dict(B=bot.TelegramReplies, C=universal_agent.UniversalAgent)
    if old:
        agents["A"] = old.TelegramReplies
    dataset = list(fixtures.cases())
    if paired:
        previous = {c.question for c in agent_cases.cases()}
        if args.bc2:
            previous.update(c.question for c in bc_cases.cases())
        assert len({c.question for c in dataset} - previous) == 100
    assert len(dataset) == 100
    order = list(range(100))
    random.Random(127).shuffle(order)
    order = [0, 30, 60] + [i for i in order if i not in (0, 30, 60)]

    def variants(i):
        if paired:
            return ("BC", "CB")[i % 2]
        return ("ABC", "BCA", "CAB")[i % 3]

    tasks = [
        (v, i)
        for i in order
        for v in variants(i)
        if not (output / f"{i:03}-{v}.json").exists() and (not args.pilot or i in (0, 30, 60))
    ]
    if not tasks:
        return
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, REDACTION_SOCKET="", MINILM_SOCKET=""))
        stack.enter_context(patch.object(usage, "limit", return_value=ceiling))
        execute = stack.enter_context(sandbox())
        seed(execute, fixtures)
        install(stack, old, fixtures)
        pool = stack.enter_context(ThreadPoolExecutor(args.workers))
        futures = [pool.submit(run_one, agents[v], v, i, dataset[i], key) for v, i in tasks]
        for n, f in enumerate(as_completed(futures), 1):
            if f.cancelled():
                continue
            row = f.result()
            v, i = row["variant"], row["index"]
            (output / f"{i:03}-{v}.json").write_text(json.dumps(row, ensure_ascii=False))
            print(
                "DONE",
                n,
                len(tasks),
                i,
                v,
                row["calls"],
                row["seconds"],
                row.get("error", ""),
                flush=True,
            )
            if row["reserved"] or not row["calls"]:
                for pending in futures:
                    pending.cancel()


if __name__ == "__main__":
    main()
