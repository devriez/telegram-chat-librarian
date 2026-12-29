"""Report new links from fixed public indexes without fetching their targets."""

import json
import re
import sys
import time
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

LAWS = "ao_1977 aufenthg_2004 ddg estg gewo gewstg hwo ihkg ksvg sgb_2 sgb_3 sgb_4 sgb_5 sgb_6 sgb_7 ustdv_1980 ustg_1980 verpackdg".split()
# Scope each catalogue to document paths on the same HTTPS origin.
CATALOGUES = {
    "ELSTER": (
        "https://www.elster.de/eportal/formulare-leistungen/alleformulare",
        r"/eportal/formulare-leistungen/alleformulare/[\w-]+",
    ),
    "BMF": (
        "https://www.bundesfinanzministerium.de/Web/DE/Themen/Steuern/Steuerarten/Umsatzsteuer/BMF_Schreiben_Allgemeines/bmf_schreiben_allgemeines.html",
        r"/Content/DE/Downloads/BMF_Schreiben/Steuerarten/Umsatzsteuer/[\w./-]+\.html",
    ),
    "BA": (
        "https://www.arbeitsagentur.de/arbeitslos-arbeit-finden/downloads-arbeitslos-arbeit-finden",
        r"/datei/[\w-]+\.pdf",
    ),
    "DRV": (
        "https://www.deutsche-rentenversicherung.de/DRV/DE/Rente/Arbeitnehmer-und-Selbststaendige/03_Selbststaendige/selbststaendige_node",
        r"/DRV/DE/Rente/Arbeitnehmer-und-Selbststaendige/03_Selbststaendige/[\w-]+|/SharedDocs/Downloads/DE/Broschueren/national/[\w-]+",
    ),
    "TK": (
        "https://www.tk.de/techniker/versicherung/gut-versichert-in-jeder-lebenslage/versichert-als-selbststaendige_2004588",
        r"/techniker/versicherung/gut-versichert-in-jeder-lebenslage/versichert-als-selbststaendige/[\w-]+",
    ),
    **{
        law: (f"https://www.gesetze-im-internet.de/{law}/", rf"/{law}/__\d+[a-z]*\.html")
        for law in LAWS
    },
}
STATE = Path.home() / ".local/state/chat-knowledge/catalogues.json"


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = {}
        self.href = ""

    def handle_starttag(self, tag, attrs):
        if tag in ("a", "tkds-list-item"):
            self.href = dict(attrs).get("href") or ""
            self.label = []

    def handle_data(self, data):
        if self.href:
            self.label.append(data)

    def handle_endtag(self, tag):
        if self.href and tag in ("a", "tkds-list-item"):
            title = " ".join(" ".join(self.label).replace("\xad", "").split())
            if title:
                self.links[self.href] = title.removeprefix("Öffnet in neuem Tab ")[:200]
            self.href = ""


def documents(name: str, html: str) -> dict[str, str]:
    page, pattern = CATALOGUES[name]
    origin = "https://" + urlsplit(page).netloc
    parser = Links()
    parser.feed(html)
    result = {}
    for href, title in parser.links.items():
        link = urlsplit(urljoin(origin + "/" if name == "BMF" else page, href.strip()))
        url = origin + link.path
        if link.scheme != "https" or link.netloc != urlsplit(page).netloc or url == page:
            continue
        if not re.fullmatch(pattern, link.path) or len(url) > 500:
            continue
        if name == "BA" and not re.search(
            r"selbst|\bEKS\b|anlageeks|einstiegsgeld|gründung", title + " " + url, re.I
        ):
            continue
        result[url] = title
    if not result:
        raise ValueError("Empty catalogue")
    return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(name: str) -> dict[str, str]:
    with build_opener(NoRedirect()).open(CATALOGUES[name][0], timeout=15) as response:
        raw = response.read(3000001)
        if len(raw) > 3000000:
            raise ValueError("Oversized catalogue")
        encoding = "iso-8859-1" if name in LAWS else "utf-8"
        return documents(name, raw.decode(encoding))


def check(send, path: Path = STATE) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    state = json.loads(path.read_text()) if path.exists() else {"seen": {}, "pending": {}}
    seen, pending = state["seen"], state["pending"]

    def save():
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False))
        tmp.replace(path)

    ok = True
    for name in CATALOGUES:
        try:
            time.sleep(0.35)
            current = fetch(name)
        except (HTTPException, OSError, ValueError) as error:
            print("Unavailable", name, type(error).__name__, flush=True)
            ok = False
            continue
        # The first successful scan per catalogue is a silent baseline.
        if name in seen:
            for url in current.keys() - set(seen[name]):
                pending[url] = f"{name} · {current[url]}"
        seen[name] = sorted(set(seen.get(name, [])) | current.keys())
    save()
    # Persist undelivered links even if they disappear from a rotating list.
    while pending:
        message = "Новые документы для проверки. В поиск пока не добавлены."
        batch = []
        for url, title in pending.items():
            entry = f"\n\n{title}\n{url}"
            if len(message) + len(entry) > 1900:
                break
            message += entry
            batch.append(url)
        if not batch or not send(message):
            return False
        for url in batch:
            del pending[url]
        save()
        if pending:
            time.sleep(1.1)
    print("Catalogues checked", len(seen), flush=True)
    return ok


if __name__ == "__main__":
    sys.path.insert(0, "/usr/local/lib/vps-backup")
    import notify

    raise SystemExit(int(not check(notify.send)))
