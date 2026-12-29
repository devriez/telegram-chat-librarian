"""Check explicit facts against the actual supporting messages before rendering."""

import re
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from src.librarian.answers.reply_protocol import IncompleteAnswer
from src.librarian.retrieval.history_dates import MONTHS

DATE = re.compile(r"(?<!\d)(\d{1,2})\s+(" + "|".join(MONTHS) + r")\b(?:\s+(\d{4}))?")
NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})[./](\d{1,2})(?:[./](\d{4}))?(?!\d)")
ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)")
WEEKLY = re.compile(
    r"\b(?:по|кажд(?:ый|ую|ое))\s+"
    r"(понедельник|вторник|сред|четверг|пятниц|суббот|воскресень)(?:ам|ям|у|е)?\b"
)
PRICE = re.compile(
    r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(евро|euro|eur|€|цент(?:а|ов)?|руб(?:ль|ля|лей)?|₽|доллар(?:а|ов)?|usd|\$)(?!\w)"
)


def currency(unit: str) -> str:
    if unit in ("евро", "euro", "eur", "€"):
        return "EUR"
    if unit.startswith(("руб", "₽")):
        return "RUB"
    if unit.startswith("цент"):
        return "cent"
    return "USD"


def facts(text: str) -> set[tuple]:
    text = text.casefold()
    text = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}\s*(?:евро|euro|eur|€))", "", text)
    result = set()
    for day in WEEKLY.findall(text):
        result.add(("weekly", day))
    for hour, minute in CLOCK.findall(text):
        result.add(("time", int(hour), int(minute)))
    for amount, unit in PRICE.findall(text):
        result.add(("price", Decimal(amount.replace(",", ".")), currency(unit)))
    # A decimal amount such as 12.50 EUR is not a calendar date.
    text = PRICE.sub(" ", text)
    for year, month, day in ISO_DATE.findall(text):
        result.add(("date", int(day), int(month), year))
    german = (
        "januar februar märz april mai juni juli august september oktober november dezember".split()
    )
    for day, month, year in re.findall(r"(?<!\d)(\d{1,2})\.\s+([a-zä]+)\s+(\d{4})\b", text):
        if month in german:
            result.add(("date", int(day), german.index(month) + 1, year))
    for day, month, year in DATE.findall(text) + NUMERIC_DATE.findall(text):
        number = MONTHS.index(month) + 1 if month in MONTHS else int(month)
        result.add(("date", int(day), number, year))
    return result


def verify(action: dict, sources: dict, period: tuple) -> None:
    if action.get("action", "answer") != "answer" or action.get("found") is not True:
        return
    for part in [action, *action["items"]]:
        text = part["summary"] if part is action else part["text"]
        required = facts(text)
        if not required:
            continue
        ids = part["ids"]
        if not ids and part is action:
            ids = [mid for item in action["items"] for mid in item["ids"]]
        supported = set()
        for mid in ids:
            row = sources[mid]
            for fact in facts(row["body"]):
                supported.add(fact)
                if fact[0] == "date":
                    supported.add((*fact[:3], ""))
            if period[0] and row.get("sent_at"):
                sent = datetime.fromisoformat(row["sent_at"]).astimezone(ZoneInfo("Europe/Berlin"))
                for year in ("", str(sent.year)):
                    supported.add(("date", sent.day, sent.month, year))
        if not required <= supported:
            raise IncompleteAnswer("unsupported date, schedule, time or price")


def matching_thread(rows: list[dict], name: str, known: set[int]) -> list[dict]:
    """Limit a named discussion to direct mentions and their reply chains."""
    if not name:
        return rows
    pattern = re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.I)
    known.update(row["message_id"] for row in rows if pattern.search(row["body"]))
    # Search may return a reply before its parent.
    while True:
        size = len(known)
        for row in rows:
            mid, parent = row["message_id"], row.get("reply_to_message_id")
            if parent and (mid in known or parent in known):
                known.update((mid, parent))
        if len(known) == size:
            break
    return [row for row in rows if row["message_id"] in known]
