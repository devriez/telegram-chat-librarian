"""Render Telegram replies using only citations from retrieved messages."""

import html
import re

UNAVAILABLE = "Сейчас не удалось проверить историю группы."
NO_ANSWER = "В истории группы ответа не нашлось."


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


def render_answer(answer, mode, evidence, chat_id, public_username, *, authors=None, official=None):
    if answer.get("found") is False:
        return NO_ANSWER
    summary = answer["summary"].strip()
    items = answer["items"]
    if not summary or not isinstance(items, list) or answer["found"] is not True:
        raise ValueError("Invalid answer")
    if mode == "group":
        summary = " ".join(summary.split())
        if len(summary) > 280:
            summary = summary[:279].rsplit(" ", 1)[0].rstrip(".,;:") + "…"

    authors = authors or {}

    def links(ids, action="пишет"):
        result = []
        kinds = []
        for message_id in dict.fromkeys(ids):
            if type(message_id) is not int or message_id not in evidence:
                continue
            if official and message_id in official:
                kinds.append("official")
                law = official[message_id]
                caption = plain(law["title"][:150])
                url = html.escape(law["url"], quote=True)
                result.append(f'<a href="{url}">{caption}</a>')
                continue
            url = message_url(chat_id, public_username, message_id)
            if not url:
                continue
            kinds.append("chat")
            caption = "Источник" if not result else f"Источник {len(result) + 1}"
            if mode == "group":
                author = plain(authors.get(message_id, "")[:80]).strip()
                caption = f"{action} {author}" if author else "в обсуждении"
            result.append(f'<a href="{url}">{caption}</a>')
        # Keep both cited source types visible even when the first three are alike.
        if mode == "group" and len(result) > 3:
            if len(set(kinds[:3])) == 1 and len(set(kinds)) == 2:
                other = next(i for i, kind in enumerate(kinds) if kind != kinds[0])
                result[2] = result[other]
        return " ".join(result[:3])

    if not evidence.intersection(
        answer["ids"] + [message_id for item in items[:10] for message_id in item["ids"]]
    ):
        raise ValueError("Answer has no supporting message")
    summary_ids = list(answer["ids"])
    if mode == "private":
        cited = set(summary_ids).union(*(item["ids"] for item in items[:10]))
        if len(cited) == 1:
            summary_ids = list(cited)
            items = [item for item in items[:10] if item.get("additional") is True]
    shown_ids = set()
    seen = {tuple(re.findall(r"\w+", summary.casefold()))}
    lines = []
    remaining = 3300 - len(summary)
    for item in items[:10]:
        detail = item["text"].strip()
        if mode == "group" and answer.get("experience"):
            # Identical outcomes from different authors are independent evidence.
            (mid,) = item["ids"]
            url = message_url(chat_id, public_username, mid)
            if mid <= 0 or mid not in evidence or not url:
                raise ValueError("Missing experience link")
            lines.append(
                f'<li>{plain(detail)} <a href="{html.escape(url, quote=True)}">Источник</a></li>'
            )
            shown_ids.add(mid)
            continue
        words = tuple(re.findall(r"\w+", detail.casefold()))
        if words in seen:
            summary_ids.extend(item["ids"])
            continue
        if not detail or len(detail) + 60 > remaining:
            continue
        seen.add(words)
        detail_text = plain(detail)
        if mode == "group":
            action = item.get("source")
            if action not in (
                "пишет",
                "уточняет",
                "сравнивает",
                "подсчитал",
                "подсчитала",
                "сравнил",
                "сравнила",
                "объясняет",
                "предупреждает",
                "предполагает",
            ):
                action = "пишет"
            if not evidence.intersection(item["ids"]):
                continue
            citations = links(item["ids"], action)
            if citations:
                shown_ids.update(item["ids"])
            lines.append(
                f"<li>{citations}: {detail_text}</li>" if citations else f"<li>{detail_text}</li>"
            )
        else:
            citations = links(item["ids"])
            shown_ids.update(item["ids"])
            lines.append("• " + " ".join(part for part in (detail_text, citations) if part))
        remaining -= len(detail) + 60
    if mode == "group":
        remaining_ids = [message_id for message_id in summary_ids if message_id not in shown_ids]
        citations = links(remaining_ids)
        if citations and not lines:
            if any(mid < 0 for mid in remaining_ids):
                lines.append(f"<li>{citations}</li>")
            else:
                lines.append(
                    f"<li>Как {citations}, {plain(summary[:1].lower() + summary[1:])}</li>"
                )
        elif citations:
            lines.append(f"<li>Об этом также {citations}</li>")
        heading = f"<b>{plain(summary)}</b>"
        if lines:
            return f"<details><summary>{heading}</summary><ul>{''.join(lines)}</ul></details>"
        return f"<p>{heading}</p>"
    summary_links = links([mid for mid in summary_ids if mid not in shown_ids])
    return "\n".join([plain(summary) + (" " + summary_links if summary_links else ""), *lines])
