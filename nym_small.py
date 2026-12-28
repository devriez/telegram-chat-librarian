"""File-only CPU inference for Wismut/nym-pii-multilingual-small."""

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

from redaction import RedactionError, Span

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
                    yield start, end
