"""Federal statutes and agency guidance. No access to chat storage."""

import csv
import json
import re
from datetime import date
from itertools import zip_longest
from pathlib import Path

from src.librarian.knowledge.topics import GUIDE_HINTS, TOPICS, topic
from src.librarian.storage.database import psql
from src.librarian.usage.embedding_usage import EmbeddingError

ROOT = Path(__file__).parent
MODEL = "voyage-4-large"
# Only reviewed URLs may be fetched. The CSV also contains unapproved candidates.
GUIDES = {
    "drv_status": "https://www.deutsche-rentenversicherung.de/DRV/DE/Rente/Arbeitnehmer-und-Selbststaendige/03_Selbststaendige/scheinselbststaendigkeit",
    "tk_side": "https://www.tk.de/techniker/versicherung/gut-versichert-in-jeder-lebenslage/versichert-als-selbststaendige/nebenberuflich-selbststaendig-krankenversicherung-2007040",
    "tk_reduce": "https://www.tk.de/techniker/versicherung/gut-versichert-in-jeder-lebenslage/versichert-als-selbststaendige/hauptberuflich-selbststaendig-beitrag-reduzieren-2007018",
    "tk_income": "https://www.tk.de/techniker/versicherung/gut-versichert-in-jeder-lebenslage/versichert-als-selbststaendige/einkommen-nachweisen-und-berechnen-2007146",
    "ba_eks": "https://www.arbeitsagentur.de/datei/hinweis-selbstaendige_ba015224.pdf",
    "elster_euer_2026": "https://www.elster.de/elsterweb/helpGlobal?themaGlobal=help_euer_ufa_77_2026",
    "elster_euer": "https://www.elster.de/elsterweb/helpGlobal?themaGlobal=help_euer_ufa_77_2025",
    "elster": "https://www.elster.de/eportal/formulare-leistungen/alleformulare/fseeun",
    "ba": "https://www.arbeitsagentur.de/grundsicherung/arbeit-finden/einstiegsgeld-selbststaendigkeit",
    "bmf": "https://www.bundesfinanzministerium.de/Content/DE/FAQ/e-rechnung.html",
    "drv": "https://www.deutsche-rentenversicherung.de/DRV/DE/Rente/Arbeitnehmer-und-Selbststaendige/03_Selbststaendige/clearingstelle-drv-bund",
    "elster_start": "https://www.elster.de/elsterweb/infoseite/unternehmensgruendung",
    "ba_grant": "https://www.arbeitsagentur.de/arbeitslos-arbeit-finden/arbeitslosengeld/gruendungszuschuss-beantragen",
    "drv_faq": "https://www.deutsche-rentenversicherung.de/DRV/DE/Rente/Arbeitnehmer-und-Selbststaendige/03_Selbststaendige/beliebte-fragen-statusfestellungsverfahren",
}
with (ROOT / "official-sources.csv").open(encoding="utf-8-sig") as file:
    catalogue = {code: (title, url) for code, title, url in list(csv.reader(file))[1:]}
LAWS = {
    code: (title, url)
    for code, (title, url) in catalogue.items()
    if re.fullmatch(r"https://www\.gesetze-im-internet\.de/[a-z0-9_]+/__[0-9]+[a-z]?\.html", url)
}
SOURCES = LAWS | {
    code: catalogue[code] for code, url in GUIDES.items() if catalogue.get(code, ("", ""))[1] == url
}


def editions() -> dict[str, tuple[str, str]]:
    """Only the year may vary. Preserve the original 2025 database key."""
    return {
        "elster_euer" if year == 2025 else f"elster_euer_{year}": (
            f"ELSTER – Anleitung zur EÜR {year}",
            f"https://www.elster.de/elsterweb/helpGlobal?themaGlobal=help_euer_ufa_77_{year}",
        )
        for year in range(2025, max(date.today().year, 2026) + 2)
    }


def rank(vector=None, *, lexical=None, topics=(), years=()):
    annual = editions()
    approved = SOURCES | annual
    # Use only codes from the fixed template, never question text in SQL.
    choices = [code for code, (title, _) in annual.items() if not years or int(title[-4:]) in years]
    allowed = ",".join(f"'{code}'" for code in choices) or "NULL"
    limit = "" if years else "LIMIT 1"
    hints = [
        (candidate, term)
        for i in topics
        if i in GUIDE_HINTS
        for code, terms in [GUIDE_HINTS[i]]
        for candidate in (choices if code == "elster_euer" else [code])
        for term in terms.split("|")
    ]
    if 40 in topics:
        # The general self-employment vector otherwise misses the liberal professions exception.
        hints.extend(
            ("aufenthg_2004_21", term) for term in ("freiberuflich", "wirtschaftliches Interesse")
        )
    payload = json.dumps(hints).encode().hex()
    if lexical is not None:
        text = lexical.encode().hex()
        query = f"plainto_tsquery('german',convert_from(decode('{text}','hex'),'UTF8'))"
        score = f"ts_rank_cd(p.terms,{query})"
        condition = f"AND p.terms @@ {query}"
    else:
        values = json.dumps([float(x) for x in vector], allow_nan=False)
        score = f"1 - (p.embedding <=> '{values}'::vector(1024))"
        condition = ""
    result = psql(f"""
        WITH hints AS (
            SELECT v->>0 AS code, v->>1 AS terms FROM jsonb_array_elements(
              convert_from(decode('{payload}','hex'),'UTF8')::jsonb) v
        ), selected_editions AS (
            SELECT code FROM public_laws
            WHERE code IN ({allowed}) AND active AND checked_at > now()-interval '31 days'
            ORDER BY code DESC {limit}
        ), scored AS (
            SELECT p.code, p.part, p.body, d.url, d.title, d.checked_at, {score} AS score
            FROM public_passages p JOIN public_laws d USING(code)
            WHERE d.active AND p.model='{MODEL}' AND d.checked_at > now()-interval '31 days'
            AND (NOT starts_with(d.code,'elster_euer') OR d.code IN (SELECT code FROM selected_editions))
            AND (valid_from IS NULL OR valid_from <= CURRENT_DATE)
            AND (valid_until IS NULL OR valid_until >= CURRENT_DATE) {condition}
        ), matches AS (
            -- Overlapping windows can repeat the same hint. Keep the best window per hint.
            SELECT DISTINCT ON (s.code,h.terms) s.code,s.part
            FROM scored s JOIN hints h ON h.code=s.code AND s.body ~* h.terms
            ORDER BY s.code,h.terms,s.score DESC,s.part
        ), candidates AS (
            SELECT s.*,EXISTS(SELECT FROM matches m WHERE m.code=s.code AND m.part=s.part) AS exact
            FROM scored s
        ), ranked AS (
            SELECT *, row_number() OVER (PARTITION BY code ORDER BY exact DESC,score DESC,part) AS n,
            bool_or(exact) OVER (PARTITION BY code) AS preferred,
            max(score) OVER (PARTITION BY code) AS best FROM candidates
        )
        SELECT coalesce(json_agg(r),'[]') FROM
        (SELECT * FROM ranked WHERE n<=2 ORDER BY preferred DESC,best DESC, code, n LIMIT 10) r
    """)
    selected = {}
    for row in json.loads(result):
        code = row["code"]
        if approved.get(code) != (row["title"], row["url"]):
            continue
        if code not in selected and len(selected) >= 5:
            break
        selected.setdefault(code, []).append(row)
    return list(selected.values())


def topic_vectors(ids: list[int]) -> dict[int, list[float]]:
    topic(ids)
    numbers = ",".join(map(str, ids))
    raw = psql(f"""
        SELECT coalesce(json_agg(json_build_array(topic_id, phrase, embedding::text::json)), '[]')
        FROM public_topic_vectors WHERE model='{MODEL}' AND topic_id IN ({numbers})
    """)
    vectors = {i: vector for i, phrase, vector in json.loads(raw) if TOPICS.get(i) == phrase}
    if set(vectors) != set(ids):
        raise EmbeddingError("Missing or stale public topic. Run knowledge sync.")
    return vectors


def merge_rankings(rankings: list) -> list:
    """Give each topic a first choice before filling the five document slots."""
    selected = {}
    for group in zip_longest(*rankings):
        for rows in group:
            if not rows:
                continue
            code = rows[0]["code"]
            if code in selected or len(selected) < 5:
                selected.setdefault(code, []).append(rows)
    merged = []
    for matches in selected.values():
        # Two topics may point to different sections of the same agency FAQ.
        unique = {}
        for group in zip_longest(*matches):
            for row in group:
                if row:
                    unique.setdefault(row["body"], row)
        merged.append(list(unique.values())[:2])
    return merged


def search_knowledge(ids: list[int], years: tuple[int, ...] = ()):
    vectors = topic_vectors(ids)
    rankings = [rank(vectors[i], topics=[i], years=years) for i in ids]
    return [
        dict(
            code=rows[0]["code"],
            kind="guidance" if rows[0]["code"] not in LAWS else "law",
            url=rows[0]["url"],
            title=rows[0]["title"],
            checked_at=rows[0]["checked_at"],
            body="\n".join(r["body"] for r in rows),
        )
        for rows in merge_rankings(rankings)
    ]
