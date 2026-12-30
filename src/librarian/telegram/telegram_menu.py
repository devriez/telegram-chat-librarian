"""Russian onboarding and private Telegram controls. No model calls."""

import re
import secrets
import time
from collections.abc import Callable

from src.librarian.privacy import withdrawals

COMMANDS = [
    ("start", "Знакомство с ботом"),
    ("help", "Как спросить бота"),
    ("privacy", "Мои данные и настройки"),
    ("delete_my_messages", "Удалить историю из базы бота"),
    ("optout", "Удалить историю и отключить обработку"),
    ("optin", "Включить обработку новых сообщений"),
]
ACTIONS = {
    "delete_my_messages": "Удалить историю",
    "optout": "Отключить и удалить",
    "optin": "Включить обработку",
}


def button(label: str, action: str) -> dict:
    return {"text": label, "callback_data": action}


def welcome(username: str, help_requested: bool, private: bool) -> str:
    intro = "" if help_requested else "Привет! Я ищу ответы в переписке нашей группы.\n\n"
    text = (
        intro
        + f"В группе отметьте меня и задайте вопрос.\n\n@{username} Как зарегистрировать Gewerbe?"
    )
    if private:
        text += "\n\nЗдесь можно просто написать вопрос."
    return text


class Menu:
    def __init__(
        self,
        api: Callable,
        chat: int,
        secret: bytes,
        username: str,
        *,
        private=False,
        answers=True,
        activity_alerts=False,
        archive: int | None = None,
    ):
        self.api = api
        self.chat = chat
        self.archive = archive
        self.secret = secret
        self.username = username
        self.private = private
        self.answers = answers
        self.activity_alerts = activity_alerts
        self.pending: dict[str, tuple[str, str, float]] = {}

    def call(self, method: str, **payload):
        try:
            self.api(method, payload)
            return True
        except (OSError, ValueError, KeyError):
            print(f"Telegram menu request failed ({method}).", flush=True)
            return False

    def register(self):
        items = [dict(command=name, description=description) for name, description in COMMANDS]
        self.call("setMyCommands", scope={"type": "all_private_chats"}, commands=items)
        self.call("deleteMyCommands", scope={"type": "chat", "chat_id": self.chat})
        self.call("setChatMenuButton", menu_button={"type": "commands"})

    def handle(self, update: dict, change: Callable, cutoffs: dict) -> bool:
        query = update.get("callback_query")
        if query is not None:
            self.call("answerCallbackQuery", callback_query_id=query["id"])
            original = query.get("message") or {}
            sender = query.get("from", {})
            chat = original.get("chat", {})
            if (
                chat.get("type") != "private"
                or chat.get("id") != sender.get("id")
                or sender.get("is_bot")
                or not original.get("message_id")
            ):
                return True
            user = sender["id"]
            key = withdrawals.author_digest(self.secret, self.chat, user)
            action = query.get("data") or ""
            if action.startswith(("yes:", "no:")):
                pending = self.pending.get(key)
                if (
                    not pending
                    or pending[0] != action.partition(":")[2]
                    or pending[2] < time.monotonic()
                ):
                    self.call(
                        "sendMessage",
                        chat_id=user,
                        text="Кнопка устарела. Откройте /privacy и повторите действие.",
                    )
                    return True
                del self.pending[key]
                action = pending[1] if action.startswith("yes:") else "cancel"
            elif action not in {"help", "privacy", *ACTIONS}:
                return True
            # A callback message belongs to the bot and predates the click.
            message = {"chat": chat, "from": sender, "date": int(time.time()), "text": "/" + action}
        else:
            message = update.get("message", {})
            chat = message.get("chat", {})
            sender = message.get("from", {})
        text = message.get("text", "").strip()
        if chat.get("type") in {"group", "supergroup"}:
            # A command suffix such as /help@bot is not a question.
            return bool(re.match(r"^/\w+(?:@\w+)?(?:\s|$)", text))
        match = re.fullmatch(
            r"/(start|help|privacy|delete_my_messages|optout|optin|(?:del|in|out)(?:_[0-9]{1,12}_[a-f0-9]{16})?|cancel)(?:@(\w+))?(?: (privacy|help))?",
            text,
        )
        if not match:
            return False
        if match[3] and match[1] != "start":
            return True
        if match[2] and match[2].lower() != self.username.lower():
            return True
        name = match[3] if match[1] == "start" and match[3] else match[1]
        if (
            not sender.get("id")
            or sender.get("is_bot")
            or message.get("sender_chat")
            or message.get("forward_origin")
            or message.get("forward_date")
            or message.get("via_bot")
        ):
            return True
        if chat.get("type") != "private" or chat.get("id") != sender["id"]:
            return True
        key = withdrawals.author_digest(self.secret, self.chat, sender["id"])
        _, paused = withdrawals.state(cutoffs, key)
        self.pending.pop(key, None)
        keyboard = []
        if name in ("start", "help"):
            if paused:
                body = "Обработка ваших сообщений и вопросов выключена."
            elif self.answers:
                body = welcome(self.username, name == "help", self.private)
            else:
                body = "Сейчас я не отвечаю на вопросы. Настройки доступны ниже."
            keyboard.append([button("Мои данные и настройки", "privacy")])
        elif name == "cancel":
            body = "Действие отменено. Настройки не изменились."
            keyboard = [[button("Мои данные и настройки", "privacy")]]
        else:

            def confirm(prompt, command):
                now = time.monotonic()
                self.pending = {uid: v for uid, v in self.pending.items() if v[2] >= now}
                nonce = secrets.token_hex(12)
                self.pending[key] = (nonce, command, now + 600)
                keyboard.extend(
                    [[button(ACTIONS[name], "yes:" + nonce)], [button("Отмена", "no:" + nonce)]]
                )
                return prompt + "\n\nПодтвердите действие в течение 10 минут."

            body = withdrawals.command(
                dict(message, text="/" + name),
                self.chat,
                self.secret,
                self.username,
                change,
                cutoffs,
                confirm=confirm,
                archive=self.archive,
            )
            if not body:
                return True
            if name == "privacy":
                if self.activity_alerts:
                    body += (
                        "\n\nБот учитывает число вопросов за последние 24 часа. "
                        "При высокой активности администратор получает в личном сообщении "
                        "ваш Telegram ID, число вопросов, расход токенов и примерную стоимость. "
                        "Текст вопросов в уведомление не входит."
                    )
                if paused:
                    keyboard.append([button("Включить обработку", "optin")])
                else:
                    keyboard.extend(
                        [
                            [button("Удалить историю", "delete_my_messages")],
                            [button("Отключить обработку", "optout")],
                        ]
                    )
            elif not keyboard:
                keyboard.append([button("Мои данные и настройки", "privacy")])
        payload = dict(chat_id=chat["id"], text=body, reply_markup={"inline_keyboard": keyboard})
        if query is not None and self.call(
            "editMessageText", message_id=original["message_id"], **payload
        ):
            return True
        self.call("sendMessage", **payload)
        return True
