"""Collector progress and an offline probe run by the VPS inside the bot container."""

import json
import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import NamedTemporaryFile

from src.librarian.embeddings import minilm
from src.librarian.privacy.local_redactor import clean
from src.librarian.settings import DATA_DIR
from src.librarian.storage.database import psql

STATUS = DATA_DIR / "collector-health.json"
SAMPLE = "Проверка работы поиска"


class Progress:
    """Track delivery and generation separately, including late answer workers."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.pending: dict[Future, float] = {}
        self.poll = self.stored = None
        self.storage_ok = True
        self._save()

    def polled(self) -> None:
        with self.lock:
            self.poll = time.monotonic()
            self._save()

    def storage(self, ok: bool) -> None:
        with self.lock:
            self.storage_ok = ok
            if ok:
                self.stored = time.monotonic()
            self._save()

    def track(self, future: Future) -> None:
        with self.lock:
            self.pending[future] = time.monotonic()
            self._save()
        # A completed future can invoke the callback immediately.
        future.add_done_callback(self._finished)

    def _finished(self, future: Future) -> None:
        with self.lock:
            self.pending.pop(future, None)
            self._save()

    def _save(self) -> None:
        try:
            with NamedTemporaryFile(dir=self.path.parent, mode="w", delete=False) as tmp:
                json.dump(
                    dict(
                        poll=self.poll,
                        stored=self.stored,
                        storage=self.storage_ok,
                        oldest=min(self.pending.values(), default=None),
                    ),
                    tmp,
                )
            os.replace(tmp.name, self.path)
        except OSError:
            print("Collector health snapshot unavailable.", flush=True)


def progress(path: Path) -> dict[str, bool]:
    try:
        data = json.loads(path.read_text())
        now = time.monotonic()
        poll, oldest = data["poll"], data["oldest"]
        return {
            "storage": data["storage"] is True,
            "telegram": poll is not None and 0 <= now - poll <= 90,
            "requests": oldest is None or 0 <= now - oldest <= 90,
        }
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def probe() -> dict[str, bool]:
    checks = {
        "database": lambda: os.getenv("CHAT_BOT_DB_HOST") and psql("SELECT 1") == "1",
        "redactor": lambda: os.getenv("REDACTION_SOCKET") and clean(SAMPLE).searchable,
        "minilm": lambda: os.getenv("MINILM_SOCKET") and minilm.encode(SAMPLE),
    }
    result = progress(STATUS)
    with ThreadPoolExecutor(max_workers=3) as pool:
        running = {name: pool.submit(check) for name, check in checks.items()}
        for name, future in running.items():
            try:
                result[name] = bool(future.result())
            except Exception:
                # A failed dependency must not hide the other results or expose its inputs.
                result[name] = False
    return result


if __name__ == "__main__":
    with redirect_stdout(None):
        result = probe()
    print(json.dumps(result))
