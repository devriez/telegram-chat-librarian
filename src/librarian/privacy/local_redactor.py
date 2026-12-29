"""One local Nym instance, isolated from the network in Compose."""

import os
from functools import cache
from pathlib import Path

from src.librarian.model_socket import request, serve
from src.librarian.privacy.nym_small import MODEL_REVISION, NymSmall
from src.librarian.privacy.redaction import RULE_REVISION, CleanText, RedactionError, redact
from src.librarian.settings import DATA_DIR


@cache
def _model() -> NymSmall:
    return NymSmall(DATA_DIR / "nym-small")


def clean(text: str) -> CleanText:
    """Standalone tools use local files. A configured socket never falls back."""
    try:
        path = os.environ.get("REDACTION_SOCKET")
        if not path:
            return redact(text, _model().detect)
        result = request(path, text)
        if (
            result["model"] == MODEL_REVISION
            and result["rules"] == RULE_REVISION
            and isinstance(result["masked"], str)
            and isinstance(result["searchable"], str)
        ):
            return CleanText(result["masked"], result["searchable"])
    except Exception:
        # Native model loaders can raise provider-specific exceptions.
        pass
    raise RedactionError("Local redactor unavailable")


def _predict(text: str) -> dict:
    result = redact(text, _model().detect)
    return dict(
        masked=result.masked,
        searchable=result.searchable,
        model=MODEL_REVISION,
        rules=RULE_REVISION,
    )


if __name__ == "__main__":
    _model()
    serve(Path(os.environ["REDACTION_SOCKET"]), _predict)
