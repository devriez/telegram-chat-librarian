"""Optional archive search in one closed, owner-only test group."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class ArchivePreview:
    destination: int
    source: int

    @classmethod
    def load(cls, root: Path, chat: int) -> "ArchivePreview | None":
        try:
            config = json.loads((root / "archive-preview.json").read_bytes())
        except FileNotFoundError:
            return None
        if not isinstance(config, dict) or set(config) != {"destination", "source"}:
            raise ValueError("Invalid archive preview settings")
        preview = cls(**config)
        if (
            type(preview.destination) is not int
            or preview.destination != chat
            or type(preview.source) is not int
            or preview.source == chat
            or not str(preview.source).startswith("-100")
            or not -(2**63) <= preview.source < -100
        ):
            raise ValueError("Invalid archive preview scope")
        return preview

    def permits(self, api: Callable, token: str, message: dict) -> bool:
        sender = message.get("from") or {}
        chat = message.get("chat") or {}
        if (
            chat.get("id") != self.destination
            or chat.get("type") not in {"group", "supergroup"}
            or chat.get("username")
            or not sender.get("id")
            or sender.get("is_bot")
            or message.get("sender_chat")
        ):
            return False
        try:
            args = {"chat_id": self.destination}
            member = api(token, "getChatMember", dict(args, user_id=sender["id"]))
            return (
                member["status"] == "creator"
                and member["user"]["id"] == sender["id"]
                and api(token, "getChatMemberCount", args) == 2
            )
        except (OSError, ValueError, KeyError, TypeError):
            return False
