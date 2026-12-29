"""Variant G. Only the search copy is rewritten."""

import json
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).parent
SEED = {}
CANONICAL = {}
for line in (ROOT / "seed.psv").read_text().splitlines():
    german, russian, *aliases = line.split("|")
    CANONICAL[german.lower()] = russian
    for name in [german, *aliases]:
        if not name or name.lower() in SEED:
            raise ValueError("Invalid seed")
        SEED[name.lower()] = russian


class Dictionary:
    def __init__(self, additions: dict[str, str]):
        self.terms = additions | SEED
        names = sorted(self.terms, key=len, reverse=True)
        self.pattern = re.compile(
            r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)", re.I
        )

    def convert(self, text: str) -> str:
        return self.pattern.sub(lambda m: self.terms.get(m[0].lower(), m[0]), text)


@lru_cache(maxsize=8)
def dictionary(payload: str) -> Dictionary:
    return Dictionary(dict(json.loads(payload or "{}")))


def normalize(chat_id: int, query: str, execute) -> str:
    payload = execute(f"""
        SELECT v.entries FROM glossary_versions v
        JOIN sources s USING (chat_id)
        WHERE s.search_enabled AND v.chat_id={int(chat_id)} AND v.active
    """)
    return dictionary(payload).convert(query)
