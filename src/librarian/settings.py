"""Shared configuration for the bot and standalone commands."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / ".bot-data"


def setting(name: str, default: str = "") -> str:
    """Prefer explicit environment values, including an intentional empty string."""
    if name in os.environ:
        return os.environ[name]
    try:
        lines = (ROOT / ".env").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return default
    for line in lines:
        key, separator, value = line.partition("=")
        if separator and key.strip() == name:
            return value.strip().strip("'\"")
    return default


def group_id() -> int:
    try:
        chat_id = int(setting("TELEGRAM_TEST_CHAT_ID"))
    except ValueError:
        chat_id = 0
    if not -(2**63) <= chat_id < 0:
        raise SystemExit("Set TELEGRAM_TEST_CHAT_ID to the negative ID of the test group.")
    return chat_id
