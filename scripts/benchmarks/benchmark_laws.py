"""VPS replay. Only bundled synthetic questions can enter the raw comparison arm."""

import csv
import json
import os
import resource
import statistics
import sys
import time
from pathlib import Path

from src.librarian.embeddings.embeddings import request_vectors
from src.librarian.knowledge import LAWS, MODEL, rank
from src.librarian.knowledge.topics import MENU, topic
from src.librarian.settings import ROOT
from src.librarian.storage.database import connect
from src.librarian.usage.embedding_usage import RateLimited, counted, ledger

OUTPUT = ROOT / "artifacts/benchmarks/laws"


def tokens():
    with ledger() as db:
        return counted(db)


def plan(questions):
    from src.librarian.answers.telegram_reply import complete_subq

    prompt = (
        "Select one to three topic IDs per question in input order. Return a JSON array of arrays "
        "of integers, [] for an unsupported question. No explanation. " + MENU
    )
    for i in range(0, len(questions), 10):
        path = OUTPUT / f"plan{i}.json"
        if not path.exists():
            text, _ = complete_subq(
                os.environ["SUBQ_API_KEY"], "test", "low", prompt, questions[i : i + 10], 60, 3500
            )
            rows = json.loads(text)
            assert len(rows) == len(questions[i : i + 10])
            path.write_text(json.dumps(rows))
        yield from json.loads(path.read_text())


def run(mode):
    if not Path("../utfdb/PG_VERSION").exists() or os.environ["CHAT_BOT_DB_HOST"] != str(
        Path.cwd().parent
    ):
        raise SystemExit("Disposable cluster required")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with (ROOT / "artifacts/reports/official-ranks.csv").open(encoding="utf-8-sig") as file:
        cases = [(r["Question"], r["Target"]) for r in csv.DictReader(file) if r["Target"] in LAWS]
    q = [x for x, _ in cases]
    if mode == "plan":
        print(len(list(plan(q))))
        return
    if mode.endswith("topics"):
        q = [topic(ids) if ids else "" for ids in plan(q)]
    if mode in {"mini", "mini_topics"}:
        import numpy as np

        from src.librarian.embeddings import minilm

        codes = []
        vec = []
        start = time.perf_counter()
        with connect() as db:
            for code, body in db.execute("SELECT code,body FROM public_passages"):
                for window in minilm.encode(body):
                    codes.append(code)
                    vec.append(window)
        matrix = np.array(vec, dtype=np.float32)
        print("mini index", len(vec), time.perf_counter() - start, flush=True)
    stats = []
    used = 0
    start_cpu = time.process_time()
    for query, (_, target) in zip(q, cases, strict=True):
        if not query:
            stats.append([0, 0, None])
            continue
        while True:
            try:
                before = tokens()
                start = time.perf_counter()
                if mode in {"mini", "mini_topics"}:
                    scores = matrix @ np.array(minilm.encode(query)[0], dtype=np.float32)
                    found = list(dict.fromkeys(codes[j] for j in np.argsort(-scores)))[:5]
                elif mode.startswith("fts"):
                    found = [r[0]["code"] for r in rank(lexical=query)]
                else:
                    (v,) = request_vectors([query], "query", model=MODEL)
                    found = [r[0]["code"] for r in rank(v)]
                duration = (time.perf_counter() - start) * 1000
                used += tokens() - before
                break
            except RateLimited as exc:
                time.sleep(exc.seconds)
        stats.append([int(target in found[:1]), int(target in found), duration])
    ms = [s[2] for s in stats if s[2] is not None]
    print(
        mode,
        len(stats),
        len(ms),
        sum(r[0] for r in stats),
        sum(r[1] for r in stats),
        sum(r[1] for r in stats[::2]),
        sum(r[1] for r in stats[1::2]),
        statistics.median(ms),
        statistics.quantiles(ms, n=100)[94],
        time.process_time() - start_cpu,
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        used,
        flush=True,
    )
    (OUTPUT / (mode + ".json")).write_text(json.dumps(stats))


if __name__ == "__main__":
    run(sys.argv[1])
