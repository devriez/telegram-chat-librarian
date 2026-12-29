"""Explicit, incremental import of reviewed federal statutes and guidance."""

import hashlib
import time
from io import BytesIO
from urllib.request import HTTPRedirectHandler, build_opener

from bs4 import BeautifulSoup

from src.librarian.embeddings.embeddings import request_vectors
from src.librarian.knowledge import GUIDES, MODEL, SOURCES, editions
from src.librarian.knowledge.index_topics import sync_topics
from src.librarian.storage.database import connect
from src.librarian.usage.embedding_usage import RateLimited


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


SIGNATURES = {
    "drv_status": "Scheinselbstständigkeit erkennen",
    "tk_side": "nebenberuflich selbstständig",
    "tk_reduce": "Beitrag als hauptberuflich",
    "ba_eks": "Ausfüllhinweise zur Anlage EKS",
    "tk_income": "Einkommensteuerbescheid",
    "elster": "Fragebogen zur steuerlichen Erfassung",
    "elster_start": "Steuernummer",
    "ba": "Einstiegsgeld",
    "ba_grant": "Gründungszuschuss",
    "bmf": "E-Rechnung",
    "drv": "Clearingstelle",
    "drv_faq": "Statusfeststellungsverfahren",
}


class NotPublished(ValueError):
    """ELSTER serves the empty help shell before a guide is published."""


def guidance(page, code):
    node = page.select_one("#content .article-text" if code == "bmf" else "main")
    if node is None:
        raise ValueError("Missing agency content")
    for unwanted in node.select("script,style,nav,footer,button,select,.bmf-navtotop,.bmf-toc"):
        unwanted.decompose()
    if code == "bmf":
        # Skip the FAQ table of contents and retain the actual answers.
        first = node.find("h2", class_=None)
        if not first:
            raise ValueError("Missing FAQ")
        for sibling in list(first.previous_siblings):
            sibling.extract()
    body = " ".join(node.get_text(" ", strip=True).replace("­", "").replace("‑", "-").split())
    if code.startswith("elster_euer"):
        year = editions()[code][0][-4:]
        heading = node.find("h2")
        if (
            not heading
            and not node.select_one(".global-help__block")
            and "Zurück zur Übersicht" in body
        ):
            raise NotPublished
        if (
            not heading
            or " ".join(heading.stripped_strings) != f"Anleitung zur EÜR {year}"
            or not node.select_one("#euerHauptvordruck")
            or not all(term in body for term in ("Betriebseinnahmen", "Betriebsausgaben"))
            or not 10000 <= len(body) <= 180000
        ):
            raise ValueError("Unexpected EÜR edition")
    elif not 200 <= len(body) <= 120000 or SIGNATURES[code] not in body:
        raise ValueError("Unexpected guidance page")
    return body


def eks_pages(raw: bytes) -> list[str]:
    from pypdf import PdfReader

    if not raw.startswith(b"%PDF-"):
        raise ValueError("Expected EKS PDF")
    try:
        pdf = PdfReader(BytesIO(raw), strict=True)
        if not 1 <= len(pdf.pages) <= 20:
            raise ValueError("Unexpected EKS page count")
        pages = [" ".join(page.extract_text().split()) for page in pdf.pages]
    except Exception as exc:
        # Malformed documents must not prevent checks of unrelated sources.
        raise ValueError("Unreadable EKS PDF") from exc
    if SIGNATURES["ba_eks"] not in pages[0] or any(not 200 <= len(p) <= 20000 for p in pages):
        raise ValueError("Unexpected EKS content")
    return pages


def extract(raw: bytes, code: str) -> str:
    if code == "ba_eks":
        return "\f".join(eks_pages(raw))
    page = BeautifulSoup(raw, "html.parser")
    if code in GUIDES or code in editions():
        return guidance(page, code)
    node = page.select_one(".jnhtml")
    if not node or not page.select_one(".jnenbez"):
        raise ValueError("Missing legal text")
    body = " ".join(node.get_text(" ", strip=True).split())
    if not 25 <= len(body) <= 200000 or body.startswith("(weggefallen)"):
        raise ValueError("Unavailable section")
    return body


def chunks(title, body):
    if "\f" in body:
        for i, page in enumerate(body.split("\f"), 1):
            yield from chunks(f"{title} (Seite {i})", page)
        return
    for start in range(0, len(body), 780):
        yield title + "\n" + body[start : start + 900]
        if start + 900 >= len(body):
            break


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def sync():
    opener = build_opener(NoRedirect())
    pending = {}
    failures = []
    sources = SOURCES | editions()
    with connect() as db:
        known = {row[0] for row in db.execute("SELECT code FROM public_laws")}

        print("Topics encoded", sync_topics(db), flush=True)
        db.execute("UPDATE public_laws SET active=false WHERE NOT (code=ANY(%s))", (list(sources),))
        for code, (title, url) in sources.items():
            time.sleep(0.35)
            try:
                with opener.open(url, timeout=12) as response:
                    raw = response.read(2000001)
                    if len(raw) > 2000000:
                        raise ValueError("Oversized document")
                    body = extract(raw, code)
            except (OSError, ValueError) as exc:
                if (
                    code not in known
                    and code not in SOURCES
                    and (isinstance(exc, NotPublished) or getattr(exc, "code", 0) == 404)
                ):
                    continue
                failures.append(code)
                print("Unavailable", code, type(exc).__name__, flush=True)
                if isinstance(exc, ValueError) or getattr(exc, "code", 0) in (404, 410):
                    db.execute("UPDATE public_laws SET active=false WHERE code=%s", (code,))
                continue
            parts = list(chunks(title, body))
            revision = digest(MODEL + url + "\n".join(parts))
            if db.execute(
                """UPDATE public_laws SET checked_at=now(),active=true
                WHERE code=%s AND revision=%s RETURNING code""",
                (code, revision),
            ).fetchone():
                continue
            pending[code] = (revision, parts)
        vectors = {
            h: v
            for h, v in db.execute(
                "SELECT digest,embedding::text FROM public_passages WHERE model=%s", (MODEL,)
            )
        }
        missing = {
            digest(t): t for _, parts in pending.values() for t in parts if digest(t) not in vectors
        }
        keys = list(missing)
        for i in range(0, len(keys), 32):
            batch = keys[i : i + 32]
            for attempt in range(4):
                try:
                    values = request_vectors([missing[h] for h in batch], "document", model=MODEL)
                    break
                except RateLimited as exc:
                    if attempt == 3:
                        raise
                    time.sleep(exc.seconds)
            vectors.update(zip(batch, map(str, values), strict=True))
        with db.transaction():
            for code, (revision, parts) in pending.items():
                title, url = sources[code]
                db.execute(
                    """INSERT INTO public_laws(code,title,url,revision) VALUES (%s,%s,%s,%s)
                    ON CONFLICT(code) DO UPDATE SET title=excluded.title,url=excluded.url,
                    revision=excluded.revision,checked_at=now(),active=true""",
                    (code, title, url, revision),
                )
                db.execute("DELETE FROM public_passages WHERE code=%s", (code,))
                with db.cursor() as cur:
                    cur.executemany(
                        """INSERT INTO public_passages(code,part,body,digest,model,embedding)
                        VALUES (%s,%s,%s,%s,%s,%s::vector)""",
                        [
                            (code, i, t, digest(t), MODEL, vectors[digest(t)])
                            for i, t in enumerate(parts)
                        ],
                    )
        print(
            "Updated", len(pending), "encoded", len(keys), "unavailable", len(failures), flush=True
        )
    return failures


if __name__ == "__main__":
    raise SystemExit(int(bool(sync())))
