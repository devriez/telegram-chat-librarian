"""Probe the production collector and report confirmed transitions to the paired operator."""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

SAMPLE = Path("/run/chat-bot-health.json")
STATE = Path("/var/lib/chat-health/incidents.json")
LABELS = {
    "docker": "нет доступа к Docker",
    "container": "ожидался один работающий контейнер бота, найдено ноль или несколько",
    "probe": "не удалось проверить состояние внутри контейнера",
    "telegram": "нет успешного опроса Telegram более 90 секунд",
    "requests": "обработка вопроса длится более 90 секунд",
    "database": "PostgreSQL не отвечает на контрольный запрос",
    "storage": "ошибка записи обновлений",
    "redactor": "недоступно обезличивание Nym",
    "minilm": "недоступен поиск MiniLM",
}
CHECKS = LABELS.keys() - {"docker", "container", "probe"}


def docker(*args: str, timeout: int) -> str:
    return subprocess.run(
        ["/usr/bin/docker", *args], check=True, capture_output=True, timeout=timeout, text=True
    ).stdout.strip()


def probe() -> dict[str, bool]:
    status = {"docker": False}
    try:
        # Exclude one-off Compose jobs such as document sync.
        rows = docker(
            "ps",
            "--filter",
            "label=com.docker.compose.project=telegram-chat-production",
            "--filter",
            "label=com.docker.compose.service=bot",
            "--format",
            '{{.ID}} {{.State}} {{.Label "com.docker.compose.oneoff"}}',
            timeout=6,
        )
        ids = [
            line.split()[0]
            for line in rows.splitlines()
            if re.fullmatch(r"[a-f0-9]{12,64} running [Ff]alse", line)
        ]
        status = {"docker": True, "container": len(ids) == 1}
        if len(ids) != 1:
            return status
        status["probe"] = False
        result = json.loads(
            docker("exec", ids[0], "python", "-m", "src.librarian.telegram.health", timeout=32)
        )
        if isinstance(result, dict):
            status.update({k: v for k, v in result.items() if k in CHECKS and type(v) is bool})
            status["probe"] = CHECKS.issubset(status)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return status


def save(path: Path, data: dict, mode: int = 0o600) -> None:
    with NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        json.dump(data, tmp)
        os.fchmod(tmp.fileno(), mode)
    os.replace(tmp.name, path)


def report(status: dict[str, bool], send, path: Path = STATE) -> bool:
    previous = json.loads(path.read_text()) if path.exists() else {}
    active = set(previous.get("active", []))
    announced = set(previous.get("announced", []))
    streak = {}
    for key in LABELS:
        # A stopped collector cannot prove that a dependency has recovered.
        if key not in status:
            continue
        last = previous.get("streak", {}).get(key, 0)
        if status[key]:
            streak[key] = min(2, max(0, last) + 1)
            if streak[key] == 2:
                active.discard(key)
        else:
            streak[key] = max(-3, min(0, last) - 1)
            if streak[key] == -3:
                active.add(key)

    if active != announced:
        if active:
            text = "⚠️ Бот группы · проблемы\n" + "\n".join(
                f"• {LABELS[k]}" for k in LABELS if k in active
            )
        else:
            text = "✅ Бот группы · работа восстановлена. Все проверки прошли."
        if active or all(status.get(k) for k in LABELS):
            if send(text):
                announced = active.copy()
    save(path, dict(active=sorted(active), announced=sorted(announced), streak=streak))
    return active == announced


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        result = probe()
        save(SAMPLE, dict(at=time.time(), status=result), 0o644)
    else:
        sys.path.insert(0, "/usr/local/lib/vps-backup")
        from notify import send

        sample = json.loads(SAMPLE.read_text())
        status = sample["status"] if 0 <= time.time() - sample["at"] < 60 else {"probe": False}
        raise SystemExit(int(not report(status, send)))
