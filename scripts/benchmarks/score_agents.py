"""Summarize synthetic agent results without making any provider requests."""

import argparse
import csv
import html
import json
import math
import re
from statistics import mean, median

from scripts.benchmarks.agent_cases import cases
from scripts.benchmarks.bc2_cases import cases as bc2_cases
from scripts.benchmarks.bc_cases import cases as bc_cases
from src.librarian.answers.reply_format import NO_ANSWER, UNAVAILABLE
from src.librarian.knowledge.routing import FAILED
from src.librarian.settings import DATA_DIR, ROOT
from src.librarian.usage.subq_usage import UNIT

OUT = DATA_DIR / "agent-abc"
DATA = list(cases())


def visible(raw):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", raw)).split())


def evaluate(row, dataset=DATA):
    case = dataset[row["index"]]
    raw = row["answer"]
    text = visible(raw)
    if case.group in ("math", "follow"):
        text = re.sub(r"(?<=\d) (?=\d{3}\b)", "", text)
    history = bool(case.mid or case.group == "missing")
    law = bool(case.law)
    exact = (
        bool(row["searches"]) == history
        and bool(row["topics"]) == law
        and (not law or any(case.law in ids for ids in row["topics"]))
    )
    links = set(re.findall(r'href="([^"]+)"', raw))
    expected = set()
    if case.mid:
        expected.add(f"https://t.me/c/123/{case.mid}")
    if law:
        expected.add(f"https://example.invalid/topic/{case.law}")
    content = (
        raw == NO_ANSWER and row["searches"] > 0
        if case.group == "missing"
        else all(re.search(p, text, re.I) for p in case.patterns)
    )
    verified = expected <= links if expected else not links
    return dict(
        number=row["index"] + 1,
        variant=row["variant"],
        group=case.group,
        question=case.question,
        prior=" / ".join(case.prior),
        passed=bool(content and verified),
        content=bool(content),
        links_ok=verified,
        route=exact,
        **(
            dict(
                parallel=row["parallel"],
                chat_hit=case.mid in row["hits"] if case.mid else "",
                returned_ids=str(sorted(set(row["hits"]))),
            )
            if "parallel" in row
            else {}
        ),
        unavailable=raw in (UNAVAILABLE, FAILED),
        seconds=row["seconds"],
        calls=row["calls"],
        searches=row["searches"],
        reads=row["reads"],
        topics=str(row["topics"]),
        input_tokens=row["input"],
        cached=row["cached"],
        output_tokens=row["output"],
        usd=row["cost"] / UNIT,
        reserved_usd=row["reserved"] / UNIT,
        expected=" | ".join(case.patterns) or NO_ANSWER,
        required_links=" ".join(sorted(expected)),
        links=" ".join(sorted(links)),
        answer=text,
    )


def results(bc=False, bc2=False):
    folder, dataset = (DATA_DIR / "agent-bc", list(bc_cases())) if bc else (OUT, DATA)
    if bc2:
        folder, dataset = DATA_DIR / "agent-bc2", list(bc2_cases())
    rows = []
    for f in sorted(folder.glob("*.json")):
        raw = json.loads(f.read_text())
        result = evaluate(raw, dataset)
        if bc2:
            result.update(
                rewrite=raw.get("rewrite", False),
                marker="[PII]" in raw["answer"],
                history_miss_without_search=NO_ANSWER in raw["answer"] and not raw["searches"],
            )
        rows.append(result)
    return rows


def table(rows):
    lines = [
        "| Variant | Pass | Route | Single call | Calls | Mean s | Median s | P95 s | USD |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for v in sorted({r["variant"] for r in rows}):
        part = [r for r in rows if r["variant"] == v]
        times = sorted(r["seconds"] for r in part)
        n = len(part)
        lines.append(
            f"| {v} | {sum(r['passed'] for r in part)}/{n} | {sum(r['route'] for r in part)}/{n} | "
            f"{sum(r['calls'] == 1 for r in part)} | {sum(r['calls'] for r in part)} | "
            f"{mean(times):.2f} | {median(times):.2f} | {times[math.ceil(n * 0.95) - 1]:.2f} | "
            f"{sum(r['usd'] for r in part):.6f} |"
        )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--bc", action="store_true")
    mode.add_argument("--bc2", action="store_true")
    args = parser.parse_args()
    bc = args.bc or args.bc2
    variants = "BC" if bc else "ABC"
    reports = ROOT / "artifacts/reports"
    reports.mkdir(parents=True, exist_ok=True)
    prefix = "agent-bc2" if args.bc2 else f"agent-{variants.lower()}"
    total = len(variants) * 100
    rows = results(args.bc, args.bc2)
    if {(r["number"], r["variant"]) for r in rows} != {
        (i, v) for i in range(1, 101) for v in variants
    }:
        raise SystemExit(f"Incomplete run: {len(rows)}/{total}")
    with (reports / f"{prefix}-results.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    k: ("'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v)
                    for k, v in row.items()
                }
            )
    lines = [
        "# Group agent comparison",
        "",
        table(rows),
        "",
        f"See [all {total} answers and checks]({prefix}-results.csv). Synthetic links identify test records only.",
        "",
        "## Method",
        "",
        (
            "B uses the intent router. C can request concurrent chat and topic retrieval in a single action. Both handle arithmetic directly. "
            if bc
            else "A uses the group answer loop at 25b2781. B uses the local intent router. C uses one policy with explicit actions. "
        )
        + "All use SubQ Savant Latest with low reasoning, a five-call ceiling and a 45-second deadline. "
        "Timing starts at the answer method and includes local masking, tool execution, validation and rendering. "
        "It excludes Telegram, setup and queueing. "
        + (
            "The paired run used up to ten workers. "
            if bc
            else "The nine pilot answers used up to six workers. The other answers used up to ten. "
        )
        + "Variants rotated within a seeded question order. Latency reflects concurrent load, including the Docker CLI.",
        "",
        "All variants use the same 40 synthetic messages, Nym Small, MiniLM and disposable PostgreSQL. "
        "The 15 public fixtures map exact topic IDs to artificial control words. This tests routing and attribution, not legal accuracy or Voyage ranking. "
        "The 15 follow-ups use identical fixed prior context rather than answers generated in earlier trials.",
        "",
        "Pass requires the listed content patterns and required link targets. Missing cases require a chat lookup and the exact missing-answer response. "
        "Route checks actual search families and the requested topic where applicable, independently of pass. "
        "An extra chat lookup counts against routing even if the answer is good. Math does not require a tool call for this metric. "
        "Pattern matching cannot fully assess tone, interpretation or unsupported extra claims. "
        "USD estimates use the local ledger rates including cached input. No Telegram, VPS or Voyage traffic.",
        "",
        "## Cache sensitivity",
        "",
        "Estimated USD at the same rates with zero cached tokens, excluding unknown usage. "
        + ", ".join(
            f"{v} {sum((r['input_tokens'] * 10 + r['output_tokens'] * 50) / UNIT for r in rows if r['variant'] == v):.6f}"
            for v in variants
        ),
        "",
        "## Resource use",
        "",
        "| Variant | Searches | Reads | Public lookups | Input | Cached | Output | Unavailable | Reserved USD |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for v in variants:
        part = [r for r in rows if r["variant"] == v]
        counts = [sum(r[key] for r in part) for key in ["searches", "reads"]]
        counts.append(sum(r["topics"] != "[]" for r in part))
        counts.extend(
            sum(r[key] for r in part)
            for key in ["input_tokens", "cached", "output_tokens", "unavailable"]
        )
        lines.append(
            f"| {v} | "
            + " | ".join(map(str, counts))
            + f" | {sum(r['reserved_usd'] for r in part):.6f} |"
        )
    if bc:
        paired = [(a, b) for a, b in zip(rows[::2], rows[1::2], strict=True)]
        assert all(
            a["number"] == b["number"] and a["variant"] == "B" and b["variant"] == "C"
            for a, b in paired
        )
        lines.extend(
            [
                "",
                "## Paired checks",
                "",
                f"Both passed {sum(a['passed'] and b['passed'] for a, b in paired)}. "
                f"B alone passed {sum(a['passed'] and not b['passed'] for a, b in paired)}. "
                f"C alone passed {sum(b['passed'] and not a['passed'] for a, b in paired)}. "
                f"Both missed {sum(not a['passed'] and not b['passed'] for a, b in paired)}.",
                "",
            ]
        )
        for v in variants:
            mixed = [r for r in rows if r["variant"] == v and r["group"] == "mixed"]
            lines.append(
                f"- {v} requested both sources concurrently on {sum(r['parallel'] for r in mixed)}/10 mixed questions. The expected chat row appeared in {sum(r['chat_hit'] for r in mixed)}/10 result sets."
            )
    if args.bc2:
        lines.extend(["", "## History and masking checks", ""])
        for v in variants:
            part = [r for r in rows if r["variant"] == v]
            lines.append(
                f"- {v} returned {sum(r['marker'] for r in part)} answers containing a masking marker "
                f"and {sum(r['history_miss_without_search'] for r in part)} standard history misses without a chat search."
            )
        retries = [r for r in rows if r["rewrite"]]
        lines.extend(
            [
                "",
                f"C attempted {len(retries)} masked-answer rewrites. "
                f"{sum(r['passed'] for r in retries)} of those turns passed. "
                "Rejected drafts were not recorded. Marker counts include rendered evidence.",
            ]
        )
    for group in dict.fromkeys(r["group"] for r in rows):
        lines.extend(["", f"## {group}", "", table([r for r in rows if r["group"] == group])])
    lines.extend(["", "## Failed checks", ""])
    for row in rows:
        if not row["passed"]:
            lines.append(
                f"- {row['number']} {row['variant']} — {row['question']} → {row['answer'][:230]}"
            )
    (reports / f"{prefix}-report.md").write_text("\n".join(lines) + "\n")
    print(table(rows))


if __name__ == "__main__":
    main()
