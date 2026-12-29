"""Extract explicit time windows from Russian chat history questions."""

import re
from datetime import timedelta

MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
HISTORY_VERB = r"(?:писали|написали|говорили|обсуждали|сообщали|сообщили|упоминали|решили)"
HISTORY_DATE = re.compile(
    r"\b(?:(?P<day>\d{1,2})\s+(?P<month>"
    + "|".join(MONTHS)
    + r")(?:\s+(?P<year>\d{4})(?:\s*г(?:ода|\.)?)?)?|"
    r"сегодня|вчера|позавчера|на прошлой неделе|в прошлом месяце)\b"
)


def history_query(question, now):
    """Only constrain message dates for clear questions about chat history."""
    text = " ".join(question.lower().split())
    fallback = (question, (None, None))
    matches = list(HISTORY_DATE.finditer(text))
    if len(matches) != 1 or not re.search(rf"\b{HISTORY_VERB}\b", text):
        return fallback
    match = matches[0]
    before, after = text[: match.start()], text[match.end() :]
    if (
        re.search(r"\b(?:с|со|по|до|после|к|на|от|между|раньше|позже|про|за период с)\s*$", before)
        or re.search(r"\b(?:будет|состоится|пройдёт|пройдет|назначили|перенесли)\b", before)
        or re.search(r"\d|[—–-]\s*$", before)
        or re.match(r"\s*(?:\d|[—–-]\s*\d)", after)
        or re.search(r"\b(?:прошлого|следующего|позапрошлого) года\b", text)
    ):
        return fallback
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    phrase = match[0]
    if phrase == "на прошлой неделе":
        end = today - timedelta(days=today.weekday())
        start = end - timedelta(days=7)
    elif phrase == "в прошлом месяце":
        end = today.replace(day=1)
        start = (end - timedelta(days=1)).replace(day=1)
    else:
        if match["day"]:
            month, day = MONTHS.index(match["month"]) + 1, int(match["day"])
            year = (
                int(match["year"])
                if match["year"]
                else today.year - int((month, day) > (today.month, today.day))
            )
            try:
                start = today.replace(year=year, month=month, day=day)
                end = start + timedelta(days=1)
            except (ValueError, OverflowError):
                return fallback
        else:
            start = today - timedelta(days={"сегодня": 0, "вчера": 1, "позавчера": 2}[phrase])
            end = start + timedelta(days=1)
    query = " ".join((before + " " + after).split()).strip(" ?!.,")
    topic = re.sub(rf"^что {HISTORY_VERB} (?:про|о|об) ", "", query)
    return topic, (start.isoformat(), end.isoformat())
