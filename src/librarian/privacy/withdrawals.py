"""Per-group deletion cutoffs shared by the collector and isolated archive database."""

import fcntl
import hmac
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile


def author_digest(secret: bytes, chat_id: int, author: int) -> str:
    return hmac.digest(secret, f"{chat_id}:{author}".encode(), "sha256").hex()


def signature(secret: bytes, chat: int, data: dict) -> str:
    payload = json.dumps([chat, data], sort_keys=True).encode()
    return hmac.digest(secret, b"withdrawals-v1:" + payload, "sha256").hex()


def state(data: dict, key: str) -> tuple[int, bool]:
    # Existing signed ledgers store a bare inclusive cutoff for deletion-only requests.
    value = data.get(key, -1)
    if type(value) is int:
        return value, False
    if type(value["until"]) is not int or type(value["paused"]) is not bool:
        raise ValueError("Invalid privacy state")
    return value["until"], value["paused"]


def permits(data: dict, key: str, sent: int) -> bool:
    until, paused = state(data, key)
    return not paused and sent > until


@contextmanager
def ledger(
    root: Path,
    chat: int,
    secret: bytes,
    request: tuple[str, int] | tuple[str, int, str] | None = None,
    *,
    initialize=False,
):
    """Serialize archive commits with withdrawals. Persist intent before touching PostgreSQL."""
    if len(secret) != 32 or chat >= 0:
        raise ValueError("Invalid deletion configuration")
    directory = root / "withdrawals"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A stable group filename also detects accidental key rotation.
    path = directory / f"{chat}.json"
    with (directory / f"{chat}.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = {}
        exists = path.exists()
        if not exists and (not initialize or os.fstat(lock.fileno()).st_size):
            raise ValueError("Restore the deletion ledger before importing")
        if exists:
            data, tag = json.loads(path.read_bytes())
            if not hmac.compare_digest(signature(secret, chat, data), tag):
                raise ValueError("Deletion ledger integrity failure")
        if request:
            key, cutoff, *action = request
            until, paused = state(data, key)
            mode = action[0] if action else "del"
            if mode not in {"del", "out", "in"}:
                raise ValueError("Invalid privacy action")
            if cutoff >= until and (mode != "in" or paused):
                if mode == "del" and not paused:
                    data[key] = cutoff
                else:
                    data[key] = {"until": cutoff, "paused": mode != "in"}
        if request or not exists:
            with NamedTemporaryFile(dir=directory, delete=False) as tmp:
                tmp.write(json.dumps([data, signature(secret, chat, data)]).encode())
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
            fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        if not os.fstat(lock.fileno()).st_size:
            lock.write("initialized")
            lock.flush()
            os.fsync(lock.fileno())
        yield data


def allowed(row: dict, cutoffs: dict, secret: bytes) -> bool:
    key = author_digest(secret, row["chat_id"], row["author_id"])
    return permits(cutoffs, key, row["sent_at"])


def purge_sql(chat: int, cutoffs: dict) -> str:
    # Only signed pseudonyms and timestamps. Both vector tables cascade from messages.
    limits = {}
    for key in cutoffs:
        until, paused = state(cutoffs, key)
        limits[key] = None if paused else until
    payload = json.dumps(limits).encode().hex()
    return f"""
        DELETE FROM messages m USING
          jsonb_each_text(convert_from(decode('{payload}','hex'),'UTF8')::jsonb) d
        WHERE m.chat_id={int(chat)} AND m.author_key=d.key
          AND (d.value IS NULL OR m.sent_at<=to_timestamp(d.value::bigint))
    """


def reconcile(db, chat: int, cutoffs: dict):
    if not cutoffs:
        return
    with db.transaction():
        db.execute("SELECT FROM sources WHERE chat_id=%s FOR UPDATE", (chat,))
        removed = db.execute(purge_sql(chat, cutoffs)).rowcount
        if removed and db.execute("SELECT to_regclass('archive_jobs')").fetchone()[0]:
            db.execute(
                """UPDATE archive_jobs SET excluded=excluded+%s,
                indexed=(SELECT count(*) FROM messages WHERE chat_id=%s AND search_body<>''),
                passages=(SELECT count(*) FROM chat_passages WHERE chat_id=%s),
                updated_at=clock_timestamp() WHERE chat_id=%s""",
                (removed, chat, chat, chat),
            )


def command(
    message: dict,
    chat: int,
    secret: bytes,
    username: str,
    change,
    cutoffs: dict,
    *,
    confirm=None,
    archive: int | None = None,
) -> str | None:
    text = message.get("text", "").strip()
    match = re.fullmatch(
        r"/(privacy|delete_my_messages|optout|optin|del|out|in)(?:_([0-9]{1,12})_([a-f0-9]{16}))?(?:@(\w+))?",
        text,
    )
    if not match or (match[4] and match[4].lower() != username.lower()):
        return None
    sender = message.get("from", {})
    user = sender.get("id")
    if (
        type(user) is not int
        or user <= 0
        or sender.get("is_bot")
        or message.get("sender_chat")
        or message.get("forward_origin")
        or message.get("forward_date")
        or message.get("via_bot")
        or message.get("chat", {}).get("type") != "private"
        or message["chat"]["id"] != user
    ):
        return ""
    key = author_digest(secret, chat, user)
    until, paused = state(cutoffs, key)
    name = match[1]
    if name == "privacy":
        status = "выключена" if paused else "включена"
        boundary = ""
        if until >= 0:
            when = datetime.fromtimestamp(until, UTC).strftime("%d.%m.%Y %H:%M:%S UTC")
            boundary = f"Сообщения по {when} включительно исключены из поиска.\n"
        return (
            f"Обработка ваших сообщений в подключённой группе {status}.\n{boundary}"
            "Бот локально обезличивает сообщения и создаёт поисковые векторы. "
            "Для ответа ИИ может получить обезличенные фрагменты. Ответ может содержать ссылку на оригинал.\n\n"
            "/delete_my_messages — удалить историю без смены режима\n"
            "/optout — удалить историю и отключить обработку сообщений и вопросов\n"
            "/optin — включить обработку только новых сообщений и вопросов\n\n"
            "В журнале сохраняются псевдоним, время и режим обработки. "
            "Удаление из базы бота не меняет оригиналы в Telegram, выданные ответы, файлы экспорта и резервные копии."
        )
    actions = {"delete_my_messages": "del", "optout": "out", "optin": "in"}
    mode = actions.get(name, name)

    def token(ts):
        # Bind the confirmation to both the action and the previous state.
        payload = f"privacy:{key}:{mode}:{ts}:{until}:{paused}".encode()
        if archive is not None:
            payload += f":archive:{archive}".encode()
        return hmac.digest(secret, payload, "sha256").hex()[:16]

    if name in actions:
        if match[2]:
            return "Проверьте команду в /privacy."
        if paused and mode != "in":
            return (
                "Обработка уже выключена. История исключена. Для возобновления используйте /optin."
            )
        if not paused and mode == "in":
            return "Обработка уже включена. Ранее удалённые сообщения останутся исключены."
        now = int(time.time())
        prompt = {
            "del": "Удалить из базы бота ваши сообщения до момента подтверждения, их векторы и связанные данные словаря? Новые сообщения будут обрабатываться.",
            "out": "Удалить вашу историю из базы бота, её векторы и связанные данные словаря и отключить обработку ваших сообщений и вопросов до /optin?",
            "in": "Возобновить обработку новых сообщений и вопросов? Бот сможет передавать обезличенные фрагменты ИИ. История и сообщения за время отказа останутся исключены.",
        }[mode]
        if archive is not None and mode in ("out", "del"):
            prompt += " Удаление затронет и ваши сообщения в подключённом архиве."
        prompt += " Оригиналы в Telegram сохраняются."
        code = f"{mode}_{now}_{token(now)}"
        if confirm:
            return confirm(prompt, code)
        return f"{prompt} Для подтверждения в течение 10 минут отправьте\n\n/{code}"
    sent = message["date"]
    if (
        not match[2]
        or not 0 <= sent - int(match[2]) <= 600
        or sent < until
        or not hmac.compare_digest(match[3], token(match[2]))
    ):
        return "Подтверждение недействительно. Начните заново через /privacy."
    if archive is not None and mode in ("out", "del"):
        change(key, sent, mode, archive_key=author_digest(secret, archive, user))
    else:
        change(key, sent, mode)
    if mode == "in":
        return "Обработка включена со следующей секунды. Старые сообщения и сообщения за время отказа не восстановятся."
    return (
        "История удалена из рабочей базы бота. Повторный импорт исключён. Архивная база очищается при синхронизации. "
        + (
            "Обработка сообщений и вопросов выключена до /optin."
            if mode == "out"
            else "Новые сообщения будут обрабатываться."
        )
    )
