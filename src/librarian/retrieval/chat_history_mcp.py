"""Expose the local test group's message history over MCP stdio."""

import json
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from src.librarian.privacy.local_redactor import clean
from src.librarian.retrieval.semantic_search import read_message, validate_search
from src.librarian.retrieval.semantic_search import search as search_history
from src.librarian.settings import group_id

mcp = FastMCP("chat-history")
MODE = os.environ.get("CHAT_BOT_HISTORY_MODE", "local")
TRACE_PATH = os.environ.get("CHAT_BOT_SEARCH_TRACE")
search_attempts = 0


def record(kind, rows=()):
    if TRACE_PATH:
        with Path(TRACE_PATH).open("a", encoding="utf-8") as trace:
            event = {"kind": kind, "ids": [row["message_id"] for row in rows]}
            if MODE == "group":
                event["authors"] = {
                    row["message_id"]: row["author_name"] for row in rows if row.get("author_name")
                }
            trace.write(json.dumps(event) + "\n")


def scoped_chat_id():
    if MODE not in {"local", "group", "private"} or (MODE != "local" and not TRACE_PATH):
        raise RuntimeError("History scope is unavailable")
    return group_id()


@mcp.tool()
def search(query: str, since: str | None = None, until: str | None = None) -> list[dict]:
    """Search the test group's history and include related replies.

    Give one search phrase per call. Optional ISO 8601 bounds are inclusive
    for since and exclusive for until. Include a timezone in timestamps.
    """
    query = validate_search(clean(query).searchable, since, until)
    global search_attempts
    if MODE != "local" and search_attempts >= 2:
        raise ValueError("The search limit for this answer has been reached.")
    search_attempts += 1
    try:
        rows = search_history(
            scoped_chat_id(), query, since, until, hybrid=True, include_authors=MODE == "group"
        )
    except Exception:
        record("error")
        raise
    record("search", rows)
    return rows


@mcp.tool()
def get_message(message: str) -> dict | None:
    """Read the full test-group message by numeric ID or its t.me/c message link."""
    chat_id = scoped_chat_id()
    try:
        result = read_message(chat_id, message, include_author=MODE != "private")
    except Exception:
        record("error")
        raise
    if result:
        record("read", [result])
    return result


if __name__ == "__main__":
    record("started")
    mcp.run(transport="stdio")
