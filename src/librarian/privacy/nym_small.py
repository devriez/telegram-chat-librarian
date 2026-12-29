"""File-only CPU inference for Wismut/nym-pii-multilingual-small."""

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path

from src.librarian.privacy.redaction import RedactionError, Span

MODEL_REVISION = "4348999cd3c2e20c49615e9af7c6bbb45b64cd85"
_SHA256 = {
    "config.json": "3f07065571e22bb73eba28ddb1fae4509c0cf703762e3bfa7a6ab2111cf7cb88",
    "model.onnx": "60c2ae1a5992e43d4022a29dcc81cc45250bdb08fd2ee472cfb4d8800bbe87aa",
    # Public model file digest, unrelated to credentials.
    "tokenizer.json": "c299144e68dfec1dc536204a7ae3712710c5c6cade9269a83f5042250d47d8de",  # gitleaks:allow
}
_KEEP = {
    "O",
    "AGE",
    "CITY",
    "COUNTRY",
    "REGION",
    "STATE",
    "DISTRICT",
    "COMPANY_NAME",
    "DATE",
    "GENDER",
    "TIME",
    "URL",
}


_GLOSS = re.compile(
    r"(?:что значит|что означает|как перевести|переведи) "
    r"(?:(?:немецкое|английское) )?слово [«\"]?([a-zäöüß]+)[»\"]?"
    r"(?: по-русски| на русский)?[?.!]?",
    re.I,
)
_GAME = re.compile(
    r"(?:для|на) (?:ночного ориентирования|ориентировании|эстафеты|эстафете|"
    r"викторины|викторине|квеста|квесте) (?:условное слово|слово на карточке)"
    r" (?:— |– |- )?«([а-яё]+)»[.!]?",
    re.I,
)
_CREATIVE = re.compile(
    r"(?:придумай (?:смешную |короткое )?(?:название|кличку|имя) для "
    r"(?:кофейни|кафе|магазина|робота|проекта|подкаста) со словом|назов[её]м робота)"
    r" [«\"]?([а-яё]+)[»\"]?[.!]?",
    re.I,
)
_NOUNS = frozenset(
    "яблоко груша слива лимон виноград банан персик апельсин вишня абрикос "
    "ива роза лилия фиалка ель клён берёза дуб сосна ромашка тюльпан".split()
)
_WORDS = frozenset(
    "apfel birne baum blume rose wasser brot haus buch sonne mond licht "
    "apple pear tree flower water bread house book sun moon light".split()
)
_OBJECTS = _NOUNS.union(
    "луна солнце звезда облако ветер радуга молния заря космос комета "
    "болт гайка винт шестерёнка шестеренка мотор колесо робот кнопка лампа".split()
)


def noun_candidate(text: str) -> Span | None:
    """Only consider a known noun in a complete, narrowly scoped phrase."""
    if len(text) > 160:
        return None
    for pattern, words in ((_GLOSS, _WORDS), (_GAME, _NOUNS), (_CREATIVE, _OBJECTS)):
        match = pattern.fullmatch(text)
        if match and match[1].lower() in words:
            return match.span(1)
    items = text.removesuffix(".").split(", ")
    # Do not reinterpret a roster of capitalized words as a list of objects.
    if len(items) >= 3 and items[0].lower() in _NOUNS and all(item in _NOUNS for item in items[1:]):
        return 0, len(items[0])
    return None


class NymSmall:
    def __init__(self, directory: Path):
        for name, digest in _SHA256.items():
            with (directory / name).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise RedactionError("Unexpected Nym file revision")

        import onnxruntime as rt
        from tokenizers import Tokenizer

        rt.disable_telemetry_events()
        labels = json.loads((directory / "config.json").read_text())["id2label"]
        self.sensitive = [i != 0 and labels[str(i)][2:] not in _KEEP for i in range(len(labels))]
        self.names = {
            int(i) for i, label in labels.items() if label[2:] in {"GIVEN_NAME", "SURNAME"}
        }
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.no_padding()
        # Overflow encodings retain offsets into the original Unicode string.
        self.tokenizer.enable_truncation(max_length=510, stride=64)
        options = rt.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        self.session = rt.InferenceSession(
            str(directory / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )

    def detect(self, text: str) -> Iterator[Span]:
        candidate = noun_candidate(text)
        if candidate:
            start, end = candidate
            word = text[start:end]
            if word.istitle():
                hits = list(self._predictions(text))
                # Never drop unrelated spans, non-name labels or rule matches.
                if hits and all(
                    label in self.names
                    and a >= start - 1
                    and b <= end
                    and (a >= start or text[a].isspace())
                    for a, b, label in hits
                ):
                    probe = text[:start] + word.lower() + text[end:]
                    if not any(self._predictions(probe)):
                        return
                for a, b, _ in hits:
                    yield a, b
                return
        for a, b, _ in self._predictions(text):
            yield a, b

    def _predictions(self, text: str) -> Iterator[tuple[int, int, int]]:
        import numpy as np

        first = self.tokenizer.encode(text)
        for window in (first, *first.overflowing):
            inputs = {
                "input_ids": np.asarray([window.ids], dtype=np.int64),
                "attention_mask": np.asarray([window.attention_mask], dtype=np.int64),
            }
            logits = self.session.run(None, inputs)[0]
            offsets = window.offsets
            if (
                logits.shape != (1, len(offsets), len(self.sensitive))
                or not np.isfinite(logits).all()
            ):
                raise RedactionError("Invalid token predictions")
            for (start, end), label in zip(offsets, logits[0].argmax(-1), strict=True):
                if end > start and self.sensitive[label]:
                    yield start, end, int(label)
