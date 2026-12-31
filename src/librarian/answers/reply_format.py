"""Render Telegram replies using only citations from retrieved messages."""

import html
import re

UNAVAILABLE = "Сейчас не могу дать надёжный ответ. Попробуйте чуть позже."
NO_ANSWER = "Недостаточно сведений для уверенного ответа."


def plain(text):
    # Links are rendered below from retrieved message IDs.
    return html.escape(re.sub(r"(?i)(?:\b(?:https?://|tg:|www\.|t\.me/)|(?<!\w)@)\S+", "", text))


def message_url(chat_id: int, public_username: str, message_id: int) -> str:
    if message_id > 0:
        if public_username:
            return f"https://t.me/{public_username}/{message_id}"
        if str(chat_id).startswith("-100"):
            return f"https://t.me/c/{str(chat_id)[4:]}/{message_id}"
    return ""


URL = re.compile(r"(?:https?://|(?:www\.)?t\.me/)[^\s<>]+", re.I)
WORD = re.compile(r"[\w§]+(?:[.,:/-]\w+)*")
LABEL = re.compile(
    r"\b(?:speaker|message_id|автор\w*|участник\w*|сообщени\w*|источник\w*)\s*[№#:]?\s*\d+\b|\[\d+\]",
    re.I,
)


def link_key(url: str) -> str:
    key = re.sub(r"^(?:https?://)?(?:www\.)?", "", url, flags=re.I)
    if key.lower().startswith("t.me/"):
        key = key.split("?")[0].casefold()
    return key.rstrip(".,;:!?/)")


def supplied_links(text: str) -> set[str]:
    return {link_key(url) for url in URL.findall(text)}


def visible(text: str) -> str:
    text = html.unescape(plain(text))
    text = re.sub(r"\(\s*\)", "", LABEL.sub("", text))
    return " ".join(text.split())


def linked(text: str, references: list[tuple[str, str]], seen: set[str]) -> str:
    """Only mark literal spans of the cleaned fact. A model never controls the URL."""
    words = list(WORD.finditer(text))
    spans = []
    for url, phrase in references:
        key = link_key(url)
        if key in seen:
            continue
        if not isinstance(phrase, str) or not 2 <= len(WORD.findall(phrase)) <= 4:
            continue
        start = text.find(phrase)
        end = start + len(phrase)
        if start < 0 or any(start < b and end > a for a, b, _ in spans):
            continue
        if not any(w.start() == start for w in words) or not any(w.end() == end for w in words):
            continue
        spans.append((start, end, url))
        seen.add(key)
    # Older responses have IDs but no selected phrases. Keep links within their fact.
    pending = list(dict.fromkeys(url for url, _ in references if link_key(url) not in seen))
    available = [w for w in words if not any(a <= w.start() < b for a, b, _ in spans)]
    for i, url in enumerate(pending):
        if not available or link_key(url) in seen:
            continue
        length = min(4, max(1, len(available) // (len(pending) - i)))
        if len(available) > length and len(pending) == 1:
            available = available[-length:]
        start = available[0].start()
        used = 1
        while used < length and not any(
            available[used - 1].end() <= a < available[used].start() for a, _, _ in spans
        ):
            used += 1
        spans.append((start, available[used - 1].end(), url))
        seen.add(link_key(url))
        available = available[used:]
    pieces = []
    cursor = 0
    for start, end, url in sorted(spans):
        pieces.append(html.escape(text[cursor:start]))
        pieces.append(
            f'<a href="{html.escape(url, quote=True)}">{html.escape(text[start:end])}</a>'
        )
        cursor = end
    return "".join(pieces) + html.escape(text[cursor:])


GENERIC_SUMMARY = re.compile(
    r"(?:(?:вот )?примеры? из (?:обсуждения|чата|переписки)|"
    r"по опыту участников(?: чата)?|опыт участников|подробности ответа|"
    r"вот что (?:нашлось|пишут в чате))[.:!…]*",
    re.I,
)
RECOMMENDATION = re.compile(
    r"(?:(?:подойд[её]т|советовали|рекомендовали) (?:также |ещ[её] )?)?"
    r"(приложение|сайт|чат|сервис) ([\w-]+)[.!]?",
    re.I,
)


def repeated_detail(summary: str, detail: str) -> bool:
    """Only collapse a complete restatement backed by the same source."""

    def normalized(text: str) -> str:
        return text.casefold().rstrip(".!")

    if any(normalized(line) == normalized(detail) for line in re.split(r"(?<=[.!])\s+", summary)):
        return True
    match = RECOMMENDATION.fullmatch(detail)
    if not match or not re.search(
        r"\b(?:попробуйте|советовали|рекомендовали|подойд[её]т)\b", summary, re.I
    ):
        return False
    if re.search(r"\b(?:не|нет|кроме|без|только|если)\b", summary, re.I):
        return False
    noun = match[1].casefold()
    forms = "приложени[еи]" if noun == "приложение" else noun + "е?"
    return bool(re.search(rf"\b{forms} {re.escape(match[2])}(?![\w-])", summary, re.I))


def format_group(heading: str, details: list[str] | None = None) -> str:
    """Compare visible text, excluding Telegram markup and URL lengths."""
    lines = list(details or [])

    def size(line):
        return len(html.unescape(re.sub(r"<[^>]*>", "", line)))

    total = size(heading) + sum(3 + size(line) for line in lines)
    if total <= 280:
        return f"<p>{heading}</p>" + (
            "<ul>" + "".join(f"<li>{line}</li>" for line in lines) + "</ul>" if lines else ""
        )
    # Prefer the first complete sentence. Never split a link or escaped entity.
    for match in re.finditer(r"(?<=[.!?])\s+", heading if size(heading) > 280 else ""):
        first = heading[: match.start()]
        if (
            first.count("<a ") == first.count("</a>")
            and size(first) <= 280
            and not first.endswith(("абз.", "г.", "т."))
        ):
            lines.insert(0, heading[match.end() :])
            heading = first
            break
    if size(heading) > 280:
        # The model can return a long single sentence with no safe break.
        lines.insert(0, heading)
        heading = "Подробности ответа"
    body = "".join(f"<li>{line}</li>" for line in lines if line)
    return f"<details><summary><b>{heading}</b></summary><ul>{body}</ul></details>"


def render_answer(
    answer, mode, evidence, chat_id, public_username, *, authors=None, official=None, excluded=()
):
    if answer.get("found") is False:
        return NO_ANSWER
    summary = visible(answer["summary"])
    items = answer["items"]
    if not summary or not isinstance(items, list) or answer["found"] is not True:
        raise ValueError("Invalid answer")
    official = official or {}
    group = mode == "group"
    if not group:
        cited = set(answer["ids"]).union(*(item["ids"] for item in items[:10]))
        if len(cited) == 1:
            answer = dict(answer, ids=list(cited))
            items = [item for item in items[:10] if item.get("additional") is True]
    seen = set(excluded)
    facts = {}
    remaining = 3700
    for item in [dict(answer, text=summary), *(items if group else items[:10])]:
        text = visible(item["text"])
        if not text:
            continue
        key = tuple(WORD.findall(text.casefold()))
        if key not in facts:
            if len(text) + 3 > remaining:
                continue
            remaining -= len(text) + 3
            facts[key] = (text, [])
        refs = facts[key][1]
        anchors = item.get("anchors", [])
        for i, mid in enumerate(item["ids"]):
            if type(mid) is not int or mid not in evidence:
                raise ValueError("Unverified citation")
            url = (
                official[mid]["url"]
                if mid in official
                else message_url(chat_id, public_username, mid)
            )
            if not url:
                continue
            phrase = anchors[i] if isinstance(anchors, list) and i < len(anchors) else ""
            refs.append((url, phrase))
    if not facts or not any(item["ids"] for item in [answer, *items]):
        raise ValueError("Answer has no supporting message")
    entries = list(facts.values())
    examples_only = (
        group and len(entries) > 1 and not entries[0][1] and GENERIC_SUMMARY.fullmatch(summary)
    )
    if group and len(entries) > 1:
        if examples_only:
            entries.pop(0)
        first, references = entries[0]
        used = {url for url, _ in references}
        entries = [entries[0]] + [
            (text, refs)
            for text, refs in entries[1:]
            if not (refs and all(url in used for url, _ in refs) and repeated_detail(first, text))
        ]
    heading, *details = [linked(text, refs, seen) for text, refs in entries]
    if not group:
        return "\n".join([heading, *("• " + line for line in details)])
    # Short peer examples need no boilerplate or arbitrary lead example.
    if examples_only and details and sum(len(text) + 3 for text, _ in entries) <= 280:
        return "<ul>" + "".join(f"<li>{line}</li>" for line in [heading, *details]) + "</ul>"
    return format_group(heading, details)
