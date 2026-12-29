"""SQL helpers for the container and standalone host utilities."""

import os
import subprocess
from threading import local

from src.librarian.settings import ROOT

_connections = local()


def connect():
    import psycopg

    return psycopg.connect(
        host=os.environ["CHAT_BOT_DB_HOST"],
        dbname="chat_bot",
        user="chat_bot",
        password=os.environ["CHAT_BOT_DB_PASSWORD"],
        autocommit=True,
        connect_timeout=5,
        options="-c statement_timeout=20000",
    )


def psql(sql):
    """Return one scalar as text, matching psql -Atq for our CLI and JSON queries."""
    if not os.environ.get("CHAT_BOT_DB_HOST"):
        # Standalone scripts and the optional MCP environment need no local driver.
        result = subprocess.run(
            [
                "docker",
                "compose",
                "exec",
                "-T",
                "db",
                "psql",
                "-XAtq",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "chat_bot",
                "-d",
                "chat_bot",
            ],
            cwd=ROOT,
            input=sql,
            text=True,
            stdout=subprocess.PIPE,
            check=True,
        )
        return result.stdout.strip()

    import psycopg

    connection = getattr(_connections, "db", None)
    try:
        if connection is None or connection.closed:
            connection = connect()
            _connections.db = connection
        with connection.execute(sql) as cursor:
            if cursor.description is None:
                return ""
            # Read raw text so SQL JSON (including null) is decoded once by the caller.
            if not cursor.rowcount:
                return ""
            value = cursor.pgresult.get_value(0, 0)
            return value.decode("utf-8") if value is not None else ""
    except psycopg.Error as error:
        if connection is not None:
            connection.close()
        print(f"Postgres: {type(error).__name__} ({error.sqlstate})", flush=True)
        raise OSError("Postgres operation failed") from None
