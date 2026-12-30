"""Voyage embedding client and local connectivity check."""

import json
from collections import OrderedDict
from concurrent.futures import Future
from hashlib import sha256
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from src.librarian.settings import setting
from src.librarian.usage.embedding_usage import (
    EmbeddingError,
    RateLimited,
    record_usage,
    request_slot,
)

MODEL = "voyage-4-lite"
DIMENSIONS = 1024
API_KEY_NAME = "VOYAGE_API_KEY"


_query_lock = Lock()
_query_cache = OrderedDict()
_pending = {}


def api_key():
    key = setting(API_KEY_NAME).strip()
    if not key:
        raise EmbeddingError(f"Set {API_KEY_NAME} in the environment or project .env.")
    return key


def embed(inputs, *, input_type):
    """Return one vector per input, in input order."""
    if input_type not in {"document", "query"}:
        raise ValueError("input_type must be document or query.")
    if not inputs:
        return []
    if input_type != "query" or len(inputs) != 1:
        return request_vectors(inputs, input_type)
    # Cache only the embedding. Each search still reads current, scoped messages.
    key = sha256(inputs[0].encode("utf-8")).digest()
    with _query_lock:
        if key in _query_cache:
            _query_cache.move_to_end(key)
            print("Voyage query cache hit", flush=True)
            return [list(_query_cache[key])]
        future = _pending.get(key)
        owner = future is None
        if owner:
            future = _pending[key] = Future()
    if not owner:
        return [list(future.result())]
    try:
        vectors = request_vectors(inputs, input_type)
        vector = tuple(vectors[0])
        with _query_lock:
            _query_cache[key] = vector
            if len(_query_cache) > 256:
                _query_cache.popitem(last=False)
        future.set_result(vector)
        return vectors
    except Exception as error:
        future.set_exception(error)
        raise
    finally:
        with _query_lock:
            _pending.pop(key, None)


def request_vectors(inputs, input_type, *, model=MODEL):
    if not inputs or input_type not in {"query", "document"}:
        raise ValueError("Expected inputs and a valid Voyage input type.")
    payload = {
        "model": model,
        "input": inputs,
        "input_type": input_type,
        "output_dimension": DIMENSIONS,
        "truncation": False,
    }
    request = Request(
        "https://api.voyageai.com/v1/embeddings",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key()}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with request_slot(input_type) as request_id:
        return _send(request, request_id, len(inputs))


def _send(request: Request, request_id: int, count: int):
    try:
        with urlopen(request, timeout=15) as response:
            result = json.load(response)
        record_usage(request_id, result["usage"]["total_tokens"])
        data = result["data"]
        rows = sorted(data, key=lambda row: row["index"])
        vectors = [row["embedding"] for row in rows]
        if [row["index"] for row in rows] != list(range(count)) or any(
            not isinstance(vector, list) or len(vector) != DIMENSIONS for vector in vectors
        ):
            raise EmbeddingError("Voyage returned unexpected embedding dimensions or indexes.")
        return vectors
    except HTTPError as error:
        if error.code == 429:
            retry = error.headers.get("Retry-After", "") if error.headers else ""
            seconds = int(retry) if retry.isdecimal() and len(retry) <= 6 else 30
            seconds = max(1, seconds)
            record_usage(request_id, 0, retry_after=seconds)
            raise RateLimited(seconds, "Voyage HTTP 429") from None
        raise EmbeddingError(f"Voyage embeddings request failed (HTTP {error.code}).") from None
    except (URLError, OSError):
        raise EmbeddingError("Could not reach the Voyage embeddings API.") from None
    except (KeyError, TypeError, ValueError):
        raise EmbeddingError("Voyage returned an invalid embedding response.") from None


if __name__ == "__main__":
    try:
        (vector,) = embed(["Где обсуждали настройку поиска по истории чата?"], input_type="query")
    except EmbeddingError as error:
        raise SystemExit(str(error)) from None
    print(f"{MODEL}: received a vector with {len(vector)} dimensions.")
