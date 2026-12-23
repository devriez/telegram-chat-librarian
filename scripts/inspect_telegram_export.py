"""Inspect a single Telegram Desktop group export offline and print aggregate counts."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

GROUP_ID_OFFSET = 10**12
PRICE_PER_MILLION = 0.02


def integer(value, *, minimum=1):
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        value = int(value)
    if type(value) is not int or value < minimum:
        raise ValueError("Invalid numeric field")
    return value


def optional_id(value):
    return None if value is None else integer(value)


def group_id(export):
    kind = export.get("type")
    if kind not in {"private_group", "private_supergroup", "public_supergroup"}:
        raise ValueError("Expected a single Telegram Desktop group export")
    raw_id = integer(export.get("id"))
    return -(raw_id if kind == "private_group" else GROUP_ID_OFFSET + raw_id)


def normalize(message, chat_id):
    body = message.get("text", "")
    if isinstance(body, list):
        body = "".join(part["text"] if isinstance(part, dict) else part for part in body)
    if not isinstance(body, str):
        raise ValueError("Invalid message text")
    if not body.strip():
        return None
    sender = message.get("from_id")
    author_id = None
    if sender is not None:
        match = re.fullmatch(r"(user|chat|channel)([1-9][0-9]*)", sender)
        if not match:
            raise ValueError("Invalid sender ID")
        kind, raw_id = match.groups()
        author_id = int(raw_id)
        if kind == "channel":
            author_id += GROUP_ID_OFFSET
        if kind != "user":
            author_id = -author_id
    sent = integer(message.get("date_unixtime"), minimum=0)
    edited = message.get("edited_unixtime")
    if edited is None and message.get("edited"):
        raise ValueError("Edited message is missing a Unix timestamp")
    revision = sent if edited is None else integer(edited, minimum=sent)
    return {
        "chat_id": chat_id,
        "message_id": integer(message.get("id")),
        "body": body,
        "author_id": author_id,
        "author_name": message.get("from"),
        "sent_at": sent,
        "telegram_revision": revision,
        "reply_to_message_id": optional_id(message.get("reply_to_message_id")),
        "topic_id": optional_id(message.get("topic_id")),
    }


def inspect(export, expected_chat_id, tokenizer=None):
    chat_id = group_id(export)
    if chat_id != expected_chat_id:
        raise ValueError("Export group ID does not match the expected Bot API chat ID")
    messages = export.get("messages")
    if not isinstance(messages, list):
        raise ValueError("Expected a messages array")
    counts = Counter(
        dict.fromkeys(
            (
                "entries",
                "service_entries",
                "empty_messages",
                "edited_empty_messages",
                "duplicates",
                "same_revision_conflicts",
                "unknown_entries",
            ),
            0,
        )
    )
    counts["entries"] = len(messages)
    rows = {}
    for position, message in enumerate(messages, 1):
        try:
            if message.get("type") == "service":
                counts["service_entries"] += 1
                continue
            if message.get("type") != "message":
                counts["unknown_entries"] += 1
                continue
            row = normalize(message, chat_id)
            if row is None:
                counts["empty_messages"] += 1
                if message.get("edited") or message.get("edited_unixtime") is not None:
                    counts["edited_empty_messages"] += 1
                continue
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError(f"Malformed entry at position {position}") from None
        mid = row["message_id"]
        previous = rows.get(mid)
        if previous is not None:
            counts["duplicates"] += 1
            if row["telegram_revision"] == previous["telegram_revision"] and row != previous:
                counts["same_revision_conflicts"] += 1
            if row["telegram_revision"] <= previous["telegram_revision"]:
                continue
        rows[mid] = row
    bodies = [row["body"] for row in rows.values()]
    report = {
        **counts,
        "group_type": export["type"],
        "text_messages": len(rows),
        "edited_text_messages": sum(
            row["telegram_revision"] != row["sent_at"] for row in rows.values()
        ),
        "explicit_topics": sum(row["topic_id"] is not None for row in rows.values()),
        "replies": sum(row["reply_to_message_id"] is not None for row in rows.values()),
        "replies_without_text_parent": sum(
            row["reply_to_message_id"] is not None and row["reply_to_message_id"] not in rows
            for row in rows.values()
        ),
        "first_sent_unix": min((row["sent_at"] for row in rows.values()), default=None),
        "last_sent_unix": max((row["sent_at"] for row in rows.values()), default=None),
        "text_utf8_bytes": sum(len(body.encode("utf-8")) for body in bodies),
    }
    if tokenizer is not None:
        token_counts = [len(tokenizer.encode(body).ids) for body in bodies]
        tokens = sum(token_counts)
        report.update(
            local_token_count=tokens,
            messages_over_32000_tokens=sum(count > 32000 for count in token_counts),
            estimated_usd_at_list_price=round(tokens / 1_000_000 * PRICE_PER_MILLION, 8),
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--chat-id", required=True, type=int, help="Expected group ID from Bot API")
    parser.add_argument("--tokenizer-json", type=Path, help="Local voyage-4-lite tokenizer.json")
    args = parser.parse_args()
    tokenizer = None
    if args.tokenizer_json:
        try:
            from tokenizers import Tokenizer
        except ImportError:
            parser.error("--tokenizer-json requires the Python tokenizers package")
        try:
            tokenizer = Tokenizer.from_file(str(args.tokenizer_json))
        except Exception:
            parser.error("Could not load the local tokenizer file")
    try:
        with args.export.open(encoding="utf-8-sig") as file:
            export = json.load(file)
        if not isinstance(export, dict):
            raise ValueError("Expected a single Telegram Desktop group export")
        report = inspect(export, args.chat_id, tokenizer)
    except ValueError as exc:
        parser.exit(1, f"Export check failed: {exc}\n")
    except OSError:
        parser.exit(1, "Could not read the export file\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
