"""Local multilingual MiniLM passage embeddings for cleaned private text."""

import hashlib
import math
import os
from functools import cache
from pathlib import Path

from src.librarian.model_socket import request, serve
from src.librarian.privacy.nym_small import MODEL_REVISION
from src.librarian.privacy.redaction import RULE_REVISION
from src.librarian.settings import DATA_DIR

REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
# v3 only refines masking of new text. Existing v2 vectors still represent
# their stored search_body with the same encoder and chunking.
INDEX = f"minilm:{REVISION}:mean128-24:{MODEL_REVISION}:v2"
DIMENSIONS = 384
ELIGIBLE = f"""m.search_body <> '' AND (m.redaction_status = 'fixture' OR (
    m.redaction_status = 'clean' AND m.redaction_model = '{MODEL_REVISION}'
    AND m.redaction_rules IN ('v2', '{RULE_REVISION}')))"""


class ModelError(Exception):
    """Retry indexing later or fall back to local keywords."""


class MiniLM:
    def __init__(self, directory: Path):
        for name, digest in (
            ("model.onnx", "10f7a088420252b26caf819236ca2c9d2987afd0fc06fec7553b542a5655a05a"),
            (
                "tokenizer.json",
                "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8",
            ),  # gitleaks:allow
        ):
            with (directory / name).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise ModelError("Unexpected MiniLM revision")

        import onnxruntime as rt
        from tokenizers import Tokenizer

        rt.disable_telemetry_events()
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.no_padding()
        self.tokenizer.enable_truncation(max_length=128, stride=24)
        options = rt.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        self.session = rt.InferenceSession(
            str(directory / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )

    def encode(self, text: str) -> list[list[float]]:
        import numpy as np

        if not text.strip() or len(text) > 16384:
            raise ModelError("Invalid input length")
        first = self.tokenizer.encode(text)
        vectors = []
        for window in (first, *first.overflowing):
            inputs = {
                key: np.asarray([values], dtype=np.int64)
                for key, values in (
                    ("input_ids", window.ids),
                    ("attention_mask", window.attention_mask),
                    ("token_type_ids", window.type_ids),
                )
            }
            hidden = self.session.run(None, inputs)[0]
            if hidden.shape != (1, len(window.ids), DIMENSIONS):
                raise ModelError("Unexpected output dimensions")
            # No padding. Include the two special tokens in sentence-transformers mean pooling.
            vector = hidden[0].mean(axis=0)
            norm = np.linalg.norm(vector)
            if not np.isfinite(norm) or norm <= 0:
                raise ModelError("Invalid embedding")
            vectors.append((vector / norm).tolist())
        return vectors


@cache
def _model() -> MiniLM:
    return MiniLM(DATA_DIR / "minilm")


def encode(text: str) -> list[list[float]]:
    try:
        path = os.environ.get("MINILM_SOCKET")
        if not path:
            return _model().encode(text)
        result = request(path, text)
        vectors = result["vectors"]
        if (
            result["index"] == INDEX
            and vectors
            and all(len(v) == DIMENSIONS and abs(math.hypot(*v) - 1) < 1e-4 for v in vectors)
        ):
            return vectors
    except Exception:
        pass
    raise ModelError("MiniLM unavailable")


if __name__ == "__main__":
    model = _model()
    serve(
        Path(os.environ["MINILM_SOCKET"]),
        lambda text: dict(index=INDEX, vectors=model.encode(text)),
    )
