"""Check the VPS Voyage counter without contacting Voyage or reading chat data."""

import json
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path("/opt/projects/chat-bot")
STATE = Path.home() / ".local/state/chat-knowledge/voyage-alerts.json"


def configured_limit(path: Path) -> int:
    # Parse only the numeric Compose setting. Never source the deployment file.
    for line in reversed(path.read_text().splitlines()):
        name, sep, value = line.partition("=")
        if sep and name.strip() == "VPS_VOYAGE_TOKEN_LIMIT":
            value = value.split("#", 1)[0].strip().strip("\"'")
            if not value:
                return 0
            if not re.fullmatch(r"[0-9]{1,18}", value):
                raise ValueError("Invalid VPS Voyage token limit")
            return int(value)
    return 0


def check(send, *, root: Path = ROOT, state: Path = STATE) -> bool:
    cap = configured_limit(root / ".env.vps")
    ledger = root / ".vps-data/.voyage-usage.sqlite3"
    if cap == 0:
        return True
    with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
        used = voyage_total(db)
    # Report the highest crossed threshold once, even after a large batch.
    reached = max((n for n in VOYAGE_THRESHOLDS if used * 100 >= cap * n), default=0)
    if not reached:
        return True
    sent = json.loads(state.read_text()) if state.exists() else {}
    if sent.get(str(cap), 0) >= reached:
        return True
    text = (
        f"Voyage · достигнут порог {reached}% локального лимита.\n"
        f"Учтено {used:,} из {cap:,} токенов. Осталось {max(0, cap - used):,}."
    ).replace(",", " ")
    if reached == 100:
        text += "\nНовые запросы к Voyage остановлены. Поиск по готовому индексу работает."
    if not send(text):
        return False
    state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    sent[str(cap)] = reached
    tmp = state.with_suffix(".tmp")
    tmp.write_text(json.dumps(sent))
    tmp.replace(state)
    return True


def deliver_pending(send, *, root: Path = ROOT, state: Path = STATE) -> bool:
    # Claim before reading so a request during delivery leaves a fresh wake-up.
    marker = root / ".vps-data/.voyage-usage.sqlite3.notify"
    pending = marker.with_suffix(".pending")
    try:
        marker.replace(pending)
    except FileNotFoundError:
        if not pending.exists():
            return True
    if not check(send, root=root, state=state):
        return False
    pending.unlink()
    return True


if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).parent), "/usr/local/lib/vps-backup"]
    from budget_alerts import VOYAGE_THRESHOLDS, voyage_total
    from notify import send

    raise SystemExit(int(not deliver_pending(send)))
else:
    from src.librarian.usage.budget_alerts import VOYAGE_THRESHOLDS, voyage_total
