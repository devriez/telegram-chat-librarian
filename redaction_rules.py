"""Character offsets for v2 rules from the second privacy benchmark."""

import re
from collections.abc import Iterator

_PATTERNS = (
    # tg
    r"(?:https?://)?t\.me/[\w_]+|(?<!\w)@\w{4,}",
    r"(?:https?://)?telegram\.me/\w+|(?<!\w)@[\w\u200b]+|(?:telegram|телеграм)\s*id\s*:\s*(?P<value>\d+)",
    r"(?:t\.me|telegram\.me|tg://resolve\?domain=)/?[\w-]+|(?<!\w)@[\w\u200b\u200d.-]{3,}",
    r"(?:tg|telegram|телеграм|user)[- _]?id\s*[:=№]?\s*(?P<value>\d{5,15})",
    r"(?:https?://)?(?:t\.me|telegram\.me)/(?:s/)?[\w-]+(?:/\d+)+(?:\?[^\s,]+)?",
    # bank
    r"\bDE\d{2}(?:[\s-]?\d){18}\b",
    r"\b(?:DE\d{2}(?:[\s-]?\d){18}|AT\d{2}(?:[\s-]?\d){16})\b",
    # tax
    r"\bDE\d{9}\b|\b\d{2,3}/\d{3}/\d{4,5}\b",
    r"(?:steuer[- ]?id|idnr|налоговый id)\.?\s*:?\s*(?P<value>\d(?:[ -]?\d){10})\b",
    r"\b(?:steuer[-. ]*(?:id(?:nr)?|nummer|nr)|id[-. ]?nr|налогов(?:ая|ый) (?:номер|ид|id)|St[. -]?Nr)\.?\s*[:=№]?\s*(?P<value>\d(?:[\s/.-]?\d){9,12})\b",
    r"\bDE(?:[\s-]?\d){9}\b",
    # phone
    r"(?<!\w)(?:\+49|0049|01[567])(?:[\s()/.-]*\d){7,13}\b",
    r"(?<!\w)(?:\+\d{1,3}|0049|0[2-9])(?:[\s()/.-]*\d){7,13}\b",
    r"\b(?:ноль|нуль|плюс|null|plus)\b(?:[ \-]*(?:ноль|один|два|три|четыре|пять|шесть|семь|восемь|девять|null|eins|zwei|drei|vier|fünf|sechs|sieben|acht|neun|\d)){6,16}\b",
    # dob
    r"(?:дата рождения|родил(?:ся|ась)|др|geboren am)\s*:?\s*(?P<value>\d{1,4}[./-]\d{1,2}[./-]\d{2,4})",
    r"(?:родил(?:ся|ась)|др)\s*(?P<value>\d+ [а-яё]+ \d{4}(?: года)?)",
    r"(?:geb(?:oren|urtstag|urtsdatum)?\.?(?: am)?|дата рождения|родил(?:ся|ась)|д[./]?р)\s*[:=-]?\s*(?P<value>\d{1,4}[./ -](?:\d{1,2}|[а-яёa-zä]{3,12})[./ -]\d{2,4})",
    r'(?:geburtstag|geburtsdatum|дата рождения|родил(?:ся|ась)|д[./]?р)(?: am)?[»”" :–—-]*(?P<value>\d{1,4}\.?[./ -]+(?:\d{1,2}|[а-яёa-zäöü]{3,12})[./ -]+\d{2,4})',
    # address
    r"\b[\w-]+(?:straße|strasse|str\.|weg|platz)\s+\d+[a-z]?(?:,\s*\d{5}\s+[\w-]+)?",
    r"\b(?:ул\.|улица)\s+[\w-]+,?\s*(?:д\.|дом)?\s*\d+",
    r"\b(?:(?:am|an der|unter den|auf der|im|in der|zum|zur|dem)\s+(?:[\w-]+\s+){1,3}|(?:[\w-]+(?:straße|strasse|str\.?|weg|platz|ring|allee|gasse|damm|ufer|markt|steig|chaussee|berg|штрассе)|штрассе [\w-]+)\s*)\d+[a-z]?(?:[-/]\d+)?(?:,?\s+\d{5}\s+[\w-]+)?",
    r"\b(?:г(?:ород)?\.?\s+[\w-]+,\s*)?(?:(?:ул(?:ица)?|проспект|пер(?:еулок)?|бул|шоссе|пр-т|набережная)\.?\s+[\w-]+|[\w-]+\s+(?:улица|переулок|проспект|шоссе))\s*,?\s*(?:д(?:ом)?\.?\s*)?\d+[а-яa-z]?(?:/\d+)?(?:\s*,?\s*(?:кв(?:артира)?|корп(?:ус)?|офис|подъезд|стр)\.?\s*\d+){0,3}",
    r"(?:\b\d{5}\s+(?-i:[A-ZÄÖÜ][\w-]+),\s*)?(?:postfach|(?:am|an der|auf dem|unter den)\s+(?:[\w-]+\s+){0,2}[\w-]+|(?<![\w-])[\w-]+(?:stra(?:ße|sse)|str\.|platz|ring|allee|weg|markt|gasse|damm))\s*\d+(?:\s?[a-z]\b)?(?:,\s*(?:hinterhaus|vorderhaus|wohnung|app\.?|\d+\.?\s*(?:og|ug|stock)|\d{5}\s+[\w-]+))*",
    r"\b(?:г\.|город)\s*[\w-]+,\s*(?:ул\.?|улица|бульвар|бул\.|пер\.|проспект|пр-т|ш\.|пл\.)\s*[\w-]+,?\s*(?:дом|д\.)?\s*\d+\w?(?:,\s*(?:кв\.|корп\.|офис|стр\.)\s*\d+)*",
    # name
    r"\b(?:анн[аеуы]|иван[ау]?|пав(?:ел|ла)|мария|марии|ольг[аеуи]|алексе[йяю]|дмитри[йяю]|ирин[аеуы]|елен[аеуы]|серге[йяю]|саш[аеуи]|светлан[аеуы]|татьян[аеуы]|никола[йяю]|anna|peter|thomas|max|julia|maria|hans|alexander)\b(?:\s+(?-i:[А-ЯЁA-ZÄÖÜ][а-яёa-zäöüß-]{2,}))?",
    r"\b(?:госпож[аеу]|господин[ау]?|спросите у|привет от|с уважением,?|зовут|подписано)\s+(?P<value>(?-i:[А-ЯЁA-ZÄÖÜ][\w-]+)(?:\s+(?-i:[А-ЯЁA-ZÄÖÜ][\w-]+)){0,2})",
    r"(?-i:\b(?:[А-ЯЁA-Z]\.\s*){1,2}[А-ЯЁA-Z][а-яёa-z]{2,})",
    r"\b(?:жен[еяю]|катерин[еаыу]|оксана|алён[аеуы]|лена|дмитрий|никита|андре[йяю]|alex|alexandra|johannes|andreas|olga|elena|sergey)\b(?:\s+(?-i:[А-ЯЁA-ZÄÖÜ][а-яёa-zäöüß-]{2,}))?",
    r"\b(?:anna|olga|maria|peter|andreas|thomas|alexander)\s+[a-zäöüß-]{3,}\b",
    r"(?:меня зовут|mein name ist)\s+(?P<value>[\w-]+(?:\s+(?-i:[А-ЯЁA-ZÄÖÜ][\w-]+))?)",
    r"\b(?:frau|herr)\s+(?P<value>(?-i:[A-ZÄÖÜ][a-zäöüß-]{2,}))",
    r"\b(?:говорил[аи]?|ответил[аи]?|подписал[аи]?)\s+(?P<value>(?=[а-яёa-z]*[а-яё])(?=[а-яёa-z]*[a-z])[а-яёa-z]{3,}\s+[а-яё]{3,})",
    # mail
    r"(?<![\w.+-])[\w.+-]+\s*(?:\(\s*at\s*\)|@|собака|\[at\])\s*[\w-]+(?:\.[\w-]+|\s+(?:\[dot\]|\(dot\)|точка)\s+[\w-]+)+",
)
_RULES = tuple(re.compile(pattern, re.IGNORECASE) for pattern in _PATTERNS)


def rule_spans(text: str) -> Iterator[tuple[int, int]]:
    for rule in _RULES:
        # Keep context such as "Steuer-ID" when only its value is sensitive.
        for match in rule.finditer(text):
            yield match.span("value") if match.groupdict().get("value") else match.span()
