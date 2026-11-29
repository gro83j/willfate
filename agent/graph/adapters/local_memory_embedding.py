from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
import hashlib
import math
import re


EMBEDDING_PROVIDER = "local_hash_char_ngram_v1"
EMBEDDING_DIM = 256
MIN_NGRAM = 2
MAX_NGRAM = 4

SPACE_RE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    return SPACE_RE.sub(" ", text.strip())


def char_ngrams(text: str, min_n: int = MIN_NGRAM, max_n: int = MAX_NGRAM) -> Iterable[str]:
    cleaned = normalize_text(text).replace(" ", "")
    if not cleaned:
        return []

    tokens: list[str] = []
    for n in range(min_n, max_n + 1):
        if len(cleaned) < n:
            continue
        for i in range(0, len(cleaned) - n + 1):
            tokens.append(cleaned[i : i + n])

    if not tokens:
        tokens.append(cleaned)
    return tokens


def hash_feature(token: str, dim: int = EMBEDDING_DIM) -> int:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "little") % dim


def encode_query(query: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """Encode a query as a dense local char-ngram vector for Neo4j vector recall.

    Empty or whitespace-only input returns a zero vector. Non-empty input returns
    an L2-normalized dense vector with deterministic hashed ngram weights.
    """

    if dim <= 0:
        raise ValueError("dim must be positive")

    vector = [0.0] * dim
    counter: Counter[int] = Counter()
    for token in char_ngrams(query):
        counter[hash_feature(token, dim)] += 1

    if not counter:
        return vector

    for idx, tf in counter.items():
        vector[idx] = 1.0 + math.log(tf)

    norm = math.sqrt(sum(value * value for value in vector))
    if norm <= 0.0:
        return [0.0] * dim
    return [value / norm for value in vector]


def cosine_dense(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError("vectors must have the same length")
    if not a:
        return 0.0

    dot = sum(left * right for left, right in zip(a, b))
    a_norm = math.sqrt(sum(value * value for value in a))
    b_norm = math.sqrt(sum(value * value for value in b))
    if a_norm <= 0.0 or b_norm <= 0.0:
        return 0.0
    return dot / (a_norm * b_norm)


__all__ = [
    "EMBEDDING_DIM",
    "EMBEDDING_PROVIDER",
    "MAX_NGRAM",
    "MIN_NGRAM",
    "char_ngrams",
    "cosine_dense",
    "encode_query",
    "hash_feature",
    "normalize_text",
]
