"""Offline Telegram Desktop inventory and explicit, restricted PostgreSQL import."""

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

from bs4 import BeautifulSoup

from scripts.archive.inspect_telegram_export import group_id, integer, normalize
from src.librarian.privacy.local_redactor import clean
from src.librarian.privacy.nym_small import MODEL_REVISION
from src.librarian.privacy.redaction import RULE_REVISION
from src.librarian.privacy.withdrawals import allowed, author_digest, ledger, permits, reconcile
from src.librarian.retrieval.history_dates import MONTHS
from src.librarian.settings import DATA_DIR
from src.librarian.storage.database import connect


def html_date(value: str) -> date:
    day, month, year = value.split(",")[0].split()
    return date(int(year), MONTHS.index(month) + 1, int(day))


def html_entries(page: Path, services: set[int]):
    soup = BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser")
    for service in soup.select(".message.service[id]"):
        services.add(int(re.fullmatch(r"message(-?\d+)", service["id"])[1]))
    for message in soup.select("div.message.default"):
        mid = integer(re.fullmatch(r"message(\d+)", message["id"])[1])
        body = message.find("div", class_="body", recursive=False)
        sent = html_date(body.find("div", class_="date", recursive=False)["title"])
        reply = body.find("div", class_="reply_to", recursive=False)
        parent = None
        if reply:
            link = reply.find("a")["href"]
            parent = integer(re.fullmatch(r"(?:messages\d*\.html)?#go_to_message(\d+)", link)[1])
        forwarded = bool(body.select_one(".forwarded_from, .forwarded.body"))
        node = body.find("div", class_="text", recursive=False)
        if node:
            for br in node.find_all("br"):
                br.replace_with("\n")
        yield mid, sent, parent, forwarded, node.get_text().strip() if node else ""
    soup.decompose()


def inventory(entries, counts: Counter, services: set[int], tokenizer=None) -> dict:
    seen, candidates, parents = set(), set(), []
    start, end = date.max, date.min
    for mid, sent, parent, forwarded, text in entries:
        if mid in seen:
            raise ValueError("Duplicate message ID")
        seen.add(mid)
        start, end = min(start, sent), max(end, sent)
        if not text:
            counts["without_text"] += 1
        if forwarded:
            counts["forwarded"] += 1
        if forwarded or not text:
            continue
        candidates.add(mid)
        if parent:
            parents.append(parent)
        if tokenizer:
            counts["estimated_windows"] += 1 + len(tokenizer.encode(text).overflowing)
    if seen & services:
        raise ValueError("Conflicting service ID")
    if not seen:
        raise ValueError("No messages")
    return dict(
        counts,
        messages=len(seen),
        first=str(start),
        last=str(end),
        original_texts=len(candidates),
        replies=len(parents),
        replies_to_original_text=sum(p in candidates for p in parents),
        service_entries=len(services),
        replies_to_service=sum(p in services for p in parents),
        replies_outside_export=sum(p not in seen and p not in services for p in parents),
    )


def preview_html(directory: Path, tokenizer=None) -> dict:
    files = list(directory.glob("messages*.html"))
    pages = [directory / f"messages{n if n > 1 else ''}.html" for n in range(1, len(files) + 1)]
    if not pages or set(files) != set(pages):
        raise ValueError("Missing or unexpected pages")
    counts = Counter(pages=len(pages))
    services = set()
    entries = (entry for page in pages for entry in html_entries(page, services))
    return dict(format="html", preview_only=True, **inventory(entries, counts, services, tokenizer))


def read_export(path: Path, expected: int | None, tokenizer=None):
    raw = path.read_bytes()
    export = json.loads(raw)
    chat = group_id(export)
    if expected is not None and chat != expected:
        raise ValueError("Group mismatch")
    services, rows, counts = set(), {}, Counter()

    def entries():
        for item in export["messages"]:
            mid = integer(item["id"])
            if item["type"] == "service":
                if mid in services:
                    raise ValueError("Duplicate service ID")
                services.add(mid)
                continue
            if item["type"] != "message":
                raise ValueError("Unexpected entry")
            sent = datetime.fromtimestamp(integer(item["date_unixtime"], minimum=0), UTC).date()
            forwarded = any(k.startswith("forwarded_from") or k == "saved_from" for k in item)
            row = normalize(item, chat)
            if row and not forwarded:
                if not row["author_id"] or row["author_id"] < 0:
                    counts["unattributed_or_channel"] += 1
                elif "via_bot" not in item and "reply_to_peer_id" not in item:
                    del row["author_name"]
                    rows[mid] = row
            yield (
                mid,
                sent,
                row["reply_to_message_id"] if row else None,
                forwarded,
                row["body"] if row else "",
            )

    report = inventory(entries(), counts, services, tokenizer)
    return dict(
        report, format="json", eligible=len(rows), sha256=hashlib.sha256(raw).hexdigest()
    ), rows


def select_rows(path: Path, digest: str, chat: int, rows: dict) -> list:
    selection = json.loads(path.read_bytes())
    ids = selection["message_ids"]
    if (
        selection["sha256"] != digest
        or selection["chat_id"] != chat
        or not isinstance(ids, list)
        or not ids
        or any(type(i) is not int or i not in rows for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Invalid scope")
    return [rows[mid] for mid in sorted(ids)]


def prepare(row: dict, secret: bytes) -> dict:
    result = clean(row["body"])
    return dict(
        chat_id=row["chat_id"],
        message_id=row["message_id"],
        author_key=author_digest(secret, row["chat_id"], row["author_id"]),
        body=result.masked if result.searchable else "",
        search_body=result.searchable,
        status="clean" if result.searchable else "empty",
        model=MODEL_REVISION,
        rules=RULE_REVISION,
        sent_at=row["sent_at"],
        revision=row["telegram_revision"],
        parent=row["reply_to_message_id"],
        topic=row["topic_id"],
    )


# Archive revisions lose ties to live updates. Never overwrite live or unversioned rows.
INSERT = """
INSERT INTO messages (chat_id,message_id,author_key,body,search_body,redaction_status,
    redaction_model,redaction_rules,sent_at,telegram_revision,telegram_update_id,
    reply_to_message_id,topic_id)
VALUES (%(chat_id)s,%(message_id)s,%(author_key)s,%(body)s,%(search_body)s,%(status)s,
    %(model)s,%(rules)s,to_timestamp(%(sent_at)s),%(revision)s,-1,%(parent)s,%(topic)s)
"""
WRITE = (
    INSERT
    + """
ON CONFLICT (chat_id,message_id) DO UPDATE SET
    body=excluded.body,search_body=excluded.search_body,redaction_status=excluded.redaction_status,
    redaction_model=excluded.redaction_model,redaction_rules=excluded.redaction_rules,
    telegram_revision=excluded.telegram_revision,reply_to_message_id=excluded.reply_to_message_id,
    topic_id=excluded.topic_id
WHERE messages.telegram_update_id=-1 AND messages.telegram_revision<excluded.telegram_revision
    AND messages.author_key=excluded.author_key AND messages.sent_at=excluded.sent_at
"""
)


def stage(chat: int, selected: list) -> int:
    secret = (DATA_DIR / "author.secret").read_bytes()
    if len(secret) != 32 or not selected or any(row["chat_id"] != chat for row in selected):
        raise ValueError("Invalid staging configuration")
    # Keep inference outside the transaction. Failure leaves the previous snapshot disabled.
    with ledger(DATA_DIR, chat, secret) as cuts:
        selected = [row for row in selected if allowed(row, cuts, secret)]
    prepared = [prepare(row, secret) for row in selected]
    with (
        connect() as db,
        ledger(DATA_DIR, chat, secret) as cuts,
        db.transaction(),
        db.cursor() as cur,
    ):
        cur.execute(
            "INSERT INTO sources(chat_id,title,search_enabled) VALUES (%s,%s,false) ON CONFLICT DO NOTHING",
            (chat, str(chat)),
        )
        cur.execute("SELECT search_enabled FROM sources WHERE chat_id=%s FOR UPDATE", (chat,))
        if cur.fetchone() != (False,):
            raise ValueError("Requires disabled source")
        cur.execute(
            "SELECT EXISTS(SELECT FROM chat_passages WHERE chat_id=%s) "
            "OR EXISTS(SELECT FROM message_embeddings WHERE chat_id=%s)",
            (chat, chat),
        )
        if cur.fetchone() != (False,):
            raise ValueError("Requires unindexed staging source")
        reconcile(db, chat, cuts)
        prepared = [row for row in prepared if permits(cuts, row["author_key"], row["sent_at"])]
        if not prepared:
            return 0
        cur.executemany(WRITE, prepared)
        changed = cur.rowcount
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--tokenizer-json", type=Path)
    parser.add_argument("--chat-id", type=int)
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.apply and not args.selection:
        parser.error("--apply requires --selection")
    if args.selection and (not args.chat_id or args.path.is_dir()):
        parser.error("Staging requires a JSON file and --chat-id")
    try:
        tokenizer = None
        if args.tokenizer_json:
            from tokenizers import Tokenizer

            tokenizer = Tokenizer.from_file(str(args.tokenizer_json))
            tokenizer.no_padding()
            tokenizer.enable_truncation(max_length=128, stride=24)
        if args.path.is_dir():
            report = preview_html(args.path, tokenizer)
        else:
            report, rows = read_export(args.path, args.chat_id, tokenizer)
            if args.selection:
                selected = select_rows(args.selection, report["sha256"], args.chat_id, rows)
                report["selected"] = len(selected)
                if args.apply:
                    report["changed"] = stage(args.chat_id, selected)
        print(json.dumps(report, indent=2))
    except Exception:
        raise SystemExit(
            "Archive check failed. Verify the input format and local configuration."
        ) from None


if __name__ == "__main__":
    main()
