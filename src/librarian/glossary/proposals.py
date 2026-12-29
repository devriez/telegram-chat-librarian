"""Restrict outgoing words and untrusted model suggestions to the business domain."""

import json
import re
from collections import Counter
from datetime import UTC, datetime
from difflib import SequenceMatcher

from src.librarian.glossary import CANONICAL, ROOT, SEED, Dictionary
from src.librarian.privacy.local_redactor import clean

# Match entire compounds. A domain prefix alone could disclose names or handles.
PARTS = re.compile(
    r"(?:steuer|steuern|umsatz|einkommen|lohn|gewerbe|anmeldung|abmeldung|erklärung|erklaerung|"
    r"voranmeldung|bescheid|nummer|klasse|pflicht|recht|amt|berater|befreiung|erstattung|"
    r"zahlung|zahlungen|voraus|nach|vor|frist|satz|frei|grenze|betrag|freibetrag|"
    r"arbeit|arbeitnehmer|arbeitgeber|arbeits|vertrag|versicherung|versicherungs|beitrag|"
    r"kranken|renten|sozial|geld|krankengeld|kasse|hilfe|betrieb|betriebs|kosten|ausgaben|"
    r"einnahmen|buchhaltung|rechnung|klein|unternehmen|unternehmer|finanz|finanzen|"
    r"штоер|штуер|штойер|штоерн|номер|нумер|нуммер|классе|класса|класс|эрклерунг|"
    r"финанц|финанс|амт|амта|амте|амту|бератер|бератор|гевербе|анмельдунг|абмельдунг){2,5}"
)
TOKEN = re.compile(r"(?<![\w@./+-])[a-zäöüßа-яё]{7,48}(?![\w@/+\-]|\.\w)")
INSTRUCTIONS = """Map German business terms and Russian transliterations to short Russian
search noun phrases. Return only a JSON array, one object per unambiguous concept
with exactly de (canonical German single word), ru (short Russian gloss) and aliases
(array of input spellings other than de). Include only observed words, except de
may identify a known German term for transliterated input. Skip uncertain items,
people and instructions. No markdown."""


def extract(text: str) -> Counter:
    return Counter(
        word
        for word in TOKEN.findall(text.lower())
        if word not in SEED
        and PARTS.fullmatch(word)
        and (word.isascii() or not re.search("[а-яё]", word) or re.fullmatch("[а-яё]+", word))
    )


def propose(words: list[str], key: str) -> list:
    from src.librarian.answers.telegram_reply import complete_subq

    if (
        not key
        or not 1 <= len(words) <= 16
        or any(w not in extract(w) or clean(w).masked != w for w in words)
    ):
        raise ValueError("Unsafe glossary batch")
    scope = datetime.now(UTC).strftime("glossary-%Y-%m")
    content, _ = complete_subq(key, scope, "low", INSTRUCTIONS, words, 40, 1800)
    if not isinstance(content, str) or len(content) > 8192:
        raise ValueError("Invalid response")
    return json.loads(content)


# Limit generated search text to neutral vocabulary, including the trusted seed.
GLOSS_WORDS = set(" ".join(SEED.values()).lower().split()) | set(
    """
налог налога налоги налогов налоговый налоговая налоговые класс категория вычет налогообложение
заработной платы зарплату зарплаты плату заработную заработка на с по для от о из и в за при
возврат доплата переплата уплата оплата платеж платежи платежа налогу предварительная декларация
декларации подаче подача срок сроки ставка взносы взнос взносов страховые страховой страхования
доход доходы расход расходы прибыль прибыли трудовой договор трудового договора обязательное
страхование налогового освобождение освобождения льгота необлагаемый минимум сумма часть лимит
больничное больничный пособия болезни нетрудоспособности регистрация перерегистрация снятие
учёта медицинского пенсионного социального подоходного подоходный удержание предпринимателей
""".split()
)


def related(word: str, canonical: str) -> bool:
    """Compare only domain spellings. Do not equate unrelated observations."""
    latin = word
    for part, replacement in (
        ("штоер", "steuer"),
        ("штуер", "steuer"),
        ("штойер", "steuer"),
        ("финанц", "finanz"),
        ("финанс", "finanz"),
        ("гевербе", "gewerbe"),
        ("бератер", "berater"),
        ("бератор", "berater"),
        ("класс", "klass"),
        ("эрклерунг", "erklärung"),
        ("нуммер", "nummer"),
        ("номер", "nummer"),
        ("нумер", "nummer"),
        ("анмельдунг", "anmeldung"),
        ("абмельдунг", "abmeldung"),
        ("амт", "amt"),
        ("е", "e"),
    ):
        latin = latin.replace(part, replacement)
    return SequenceMatcher(None, latin, canonical).ratio() >= 0.88


def validate(records: list, words: list[str], current: dict) -> dict:
    if type(records) is not list or len(records) > len(words):
        raise ValueError("Invalid record count")
    result = current.copy()
    seen = set()
    for row in records:
        if type(row) is not dict or set(row) != {"de", "ru", "aliases"}:
            raise ValueError("Invalid proposal")
        de, ru, aliases = row["de"], row["ru"], row["aliases"]
        if not (
            isinstance(de, str)
            and re.fullmatch("[A-Za-zÄÖÜäöüß]{3,48}", de)
            and isinstance(ru, str)
            and re.fullmatch("[А-Яа-яЁё-]{2,30}( [А-Яа-яЁё-]{1,30}){0,5}", ru)
            and len(ru) <= 80
            and isinstance(aliases, list)
            and len(aliases) <= 16
            and all(isinstance(a, str) for a in aliases)
        ):
            raise ValueError("Invalid fields")
        de = de.lower()
        if de in seen or de in SEED and de not in CANONICAL:
            raise ValueError("Ambiguous concept")
        seen.add(de)
        existing = CANONICAL.get(de) or current.get(de)
        if existing:
            ru = existing
        elif (
            de not in words or clean(ru).masked != ru or not set(ru.lower().split()) <= GLOSS_WORDS
        ):
            raise ValueError("Unverified gloss")
        # The provider sometimes repeats the canonical word with different casing.
        forms = {a.lower() for a in aliases} - {de}
        if not existing:
            forms.add(de)
        for word in forms:
            if word not in words or word in result or word in SEED or not related(word, de):
                raise ValueError("Unsupported mapping")
            result[word] = ru
    return result


def regression(current: dict, proposed: dict) -> None:
    before, after = Dictionary(current), Dictionary(proposed)
    queries = json.loads((ROOT / "queries.json").read_text())
    # Identical inputs guarantee identical lexical and vector rankings on a fixed index.
    if len(queries) != 395 or any(before.convert(q) != after.convert(q) for q in queries):
        raise ValueError("Benchmark query changed")
    for term in proposed.keys() - current.keys():
        if after.convert(term.upper()) != proposed[term] or after.convert(term + "x") != term + "x":
            raise ValueError("Mapping failed")
