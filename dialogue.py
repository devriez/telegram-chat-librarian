"""Short-lived, process-local Telegram dialogue state and follow-up resolution."""

import re
import time
from dataclasses import dataclass
from threading import Lock, Timer

Key = tuple[int, int, int]
TTL = 900
CAPACITY = 512
TITLE = re.compile(r'«([^«»\n]{1,80})»|"([^"\n]{1,80})"')
FOLLOW_UP = re.compile(
    r"^(?:а|и|тогда|ещё|сколько стоит вход|когда именно|почему именно)\b"
    r"|^(?:когда|где|во сколько|почему|сколько стоит|что нужно|как добраться)[?!. ]*$"
    r"|\b(?:это|этого|этой|этом|туда|там|оттуда|его|её|ее|их|него|неё|них|ним|ней|они)\b",
    re.I,
)


def conversation_key(message: dict) -> Key:
    return (message["chat"]["id"], message["from"]["id"], message.get("message_thread_id") or 0)


def title(text: str) -> str:
    names = [a or b for a, b in TITLE.findall(text)]
    return names[0] if len(names) == 1 else ""


@dataclass(frozen=True, repr=False)
class Exchange:
    question: str
    answer: str
    subject: str


@dataclass
class Turn:
    previous: tuple[Exchange, ...] = ()
    pending: Exchange | None = None

    def resolve(self, question: str) -> str:
        # Explicit titles and standalone questions start a new topic.
        if not self.previous or TITLE.search(question) or not FOLLOW_UP.search(question):
            self.previous = ()
            return question
        subject = self.previous[-1].subject
        follow = re.sub(r"^(?:а|и)\s+", "", question, flags=re.I)
        if title(subject):
            return f"{follow.rstrip('?')} (тема: {subject})?"
        return f"{follow.rstrip('?')} (исходный вопрос: {subject})?"

    def remember(self, question: str, summary: str) -> None:
        if self.previous:
            subject = self.previous[-1].subject
        else:
            name = title(question)
            subject = f"«{name}»" if name else question.rstrip("?")[:240]
        self.pending = Exchange(question[:512], summary[:800], subject)


class DialogueMemory:
    """Expire individual exchanges even when the process has no traffic."""

    def __init__(self):
        self._data: dict[Key, list[tuple[float, Exchange]]] = {}
        self._lock = Lock()
        self._timer: Timer | None = None

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def begin(self, key: Key) -> Turn:
        with self._lock:
            now = time.monotonic()
            return Turn(tuple(x for end, x in self._data.get(key, []) if end > now))

    def commit(self, key: Key, turn: Turn) -> None:
        with self._lock:
            now = time.monotonic()
            old = self._data.pop(key, [])
            if turn.pending:
                keep = [(end, x) for end, x in old if end > now and x in turn.previous]
                self._data[key] = keep[-1:] + [(now + TTL, turn.pending)]
                if len(self._data) > CAPACITY:
                    del self._data[next(iter(self._data))]
                if self._timer is None:
                    self._schedule(TTL)

    def _schedule(self, delay: float):
        self._timer = Timer(delay, self._expire)
        self._timer.daemon = True
        self._timer.start()

    def _expire(self):
        with self._lock:
            now = time.monotonic()
            self._timer = None
            for key, items in list(self._data.items()):
                live = [pair for pair in items if pair[0] > now]
                if live:
                    self._data[key] = live
                else:
                    del self._data[key]
            if self._data:
                self._schedule(min(items[0][0] for items in self._data.values()) - now)
