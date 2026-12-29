"""Opt-in synthetic end-to-end check without Telegram delivery."""

import os
import time
from pathlib import Path

from src.librarian.answers.telegram_reply import TelegramReplies
from src.librarian.embeddings.telegram_embed_worker import process_batch
from src.librarian.storage.database import psql
from src.librarian.telegram.telegram_collect import store_message


def run(chat):
    if (
        os.getenv("RUN_LAW_DIALOGUE") != "1"
        or not Path("../utfdb/PG_VERSION").exists()
        or os.environ["CHAT_BOT_DB_HOST"] != str(Path.cwd().parent)
    ):
        raise SystemExit("Disposable cluster and explicit opt-in required")
    assert not psql(f"SELECT 1 FROM sources WHERE chat_id={chat}")
    for mid, text in enumerate(
        [
            "Я подавал возражение на решение налоговой через портал ELSTER.",
            "Налоговый номер мне прислали по почте через две недели.",
        ],
        1,
    ):
        store_message(
            {
                "message": {
                    "chat": {"id": chat, "type": "supergroup"},
                    "message_id": mid,
                    "date": 1700000000 + mid,
                    "text": text,
                },
                "update_id": mid,
            },
            chat,
            b"K" * 32,
        )
    while process_batch(chat):
        pass
    agent = object.__new__(TelegramReplies)
    agent.chat_id, agent.username, agent.public_username = chat, "synthetic_bot", ""
    agent.usage_scope = "test"
    agent.key = os.environ["SUBQ_API_KEY"]
    agent.reasoning_effort = "low"
    agent.knowledge_enabled = True
    for mode, query, expected in [
        ("group", "Как участники группы подавали возражение на решение налоговой?", ["t.me/"]),
        ("group", "А какой официальный срок для этого по закону?", ["ao_1977/__355.html"]),
        (
            "group",
            "Как участники подавали Einspruch и какая форма предусмотрена законом?",
            ["t.me/", "ao_1977/__357.html"],
        ),
        (
            "private",
            "Где в законе перечислены свободные профессии для Freiberufler?",
            ["estg/__18.html"],
        ),
    ]:
        key = (chat if mode == "group" else 7, 7, 0)
        turn = agent.memory.begin(key)
        started = time.monotonic()
        result = agent.answer(mode, query, turn=turn)
        agent.memory.commit(key, turn)
        print(
            mode,
            len(turn.previous),
            round(time.monotonic() - started, 2),
            all(x in result for x in expected),
            result[:800],
            flush=True,
        )


if __name__ == "__main__":
    run(-1008888111)
