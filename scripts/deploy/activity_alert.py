"""One systemd socket connection per private warning. No caller-supplied text or recipient."""

import json
import sys
from contextlib import redirect_stdout


def render(payload: list) -> str:
    if payload == [0, [[600, 10, 0, 0, 0]]]:
        return "Тест · Высокая активность — 10 вопросов за 10 минут. Данные вымышленные. Ограничений нет."
    user, windows = payload
    if type(user) is not int or not 0 < user < 2**52 or not 1 <= len(windows) <= 2:
        raise ValueError("Invalid activity warning")
    lines = [f"Высокая активность · Telegram ID {user}"]
    for row in windows:
        if not all(type(n) is int and 0 <= n < 2**63 for n in row):
            raise ValueError("Invalid counter")
        seconds, count, tokens, cost, unknown = row
        if seconds not in (600, 86400) or count < (10 if seconds == 600 else 30) or unknown > count:
            raise ValueError("Invalid window")
        window = "10 минут" if seconds == 600 else "24 часа"
        line = f"За {window} — {count} запросов, {tokens} токенов, ≈ ${cost / 100_000_000:.6f}."
        if unknown:
            line += f" Неполные данные о расходе по запросам — {unknown}."
        lines.append(line)
    return "\n".join(lines)


def deliver(stream, send) -> bool:
    try:
        data = stream.readline(512)
        if not data.endswith(b"\n"):
            return False
        text = render(json.loads(data))
        # The existing backup notifier echoes text. Keep IDs off stdout and the journal.
        with redirect_stdout(None):
            return send(text)
    except (OSError, ValueError, TypeError, KeyError):
        return False


if __name__ == "__main__":
    sys.path.insert(0, "/usr/local/lib/vps-backup")
    from notify import send

    print("OK" if deliver(sys.stdin.buffer, send) else "ERROR")
