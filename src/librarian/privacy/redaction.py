"""Local redaction. No raw text or partial output in error messages."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import chain

from src.librarian.privacy.redaction_rules import rule_spans

type Span = tuple[int, int]
RULE_REVISION = "v3"


class RedactionError(Exception):
    """The caller must withhold the input and invalidate any older copy."""


@dataclass(frozen=True, repr=False)
class CleanText:
    masked: str
    searchable: str


def _render(text: str, spans: Iterable[Span]) -> CleanText:
    merged: list[Span] = []
    for start, end in sorted(spans):
        if not 0 <= start < end <= len(text):
            raise RedactionError("Invalid redaction offset")
        if merged and start <= merged[-1][1]:
            left, right = merged[-1]
            merged[-1] = left, max(right, end)
        else:
            merged.append((start, end))

    parts = []
    cursor = 0
    for start, end in merged:
        # Token offsets may include the space before a name.
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if start == end:
            continue
        parts.append(text[cursor:start])
        cursor = end
    parts.append(text[cursor:])
    return CleanText("[PII]".join(parts), " ".join(" ".join(parts).split()))


def redact(text: str, detect: Callable[[str], Iterable[Span]]) -> CleanText:
    try:
        if not isinstance(text, str) or len(text) > 16384:
            raise RedactionError("Unsupported input")
        if not text.strip():
            return CleanText("", "")
        return _render(text, chain(rule_spans(text), detect(text)))
    except Exception:
        # A tokenizer exception may include the original input.
        raise RedactionError("Local redaction failed") from None
