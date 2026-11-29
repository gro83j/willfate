from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import math
import re
from typing import Iterable


SPACE_RE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    return SPACE_RE.sub(" ", text.strip())


def char_ngrams(text: str, min_n: int = 2, max_n: int = 4) -> Iterable[str]:
    cleaned = normalize_text(text)
    cleaned = cleaned.replace(" ", "")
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


def hash_feature(token: str, dim: int) -> int:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "little") % dim


def build_sparse_tfidf(
    texts: list[str], dim: int = 4096
) -> tuple[list[dict[int, float]], list[float], dict[int, float]]:
    tf_docs: list[Counter[int]] = []
    df = defaultdict(int)

    for text in texts:
        counter: Counter[int] = Counter()
        for token in char_ngrams(text):
            idx = hash_feature(token, dim)
            counter[idx] += 1
        tf_docs.append(counter)
        for idx in counter:
            df[idx] += 1

    n_docs = max(len(tf_docs), 1)
    idf = {idx: math.log((n_docs + 1.0) / (freq + 1.0)) + 1.0 for idx, freq in df.items()}

    vectors: list[dict[int, float]] = []
    norms: list[float] = []
    for counter in tf_docs:
        vec: dict[int, float] = {}
        sq_sum = 0.0
        for idx, tf in counter.items():
            weight = (1.0 + math.log(tf)) * idf.get(idx, 1.0)
            vec[idx] = weight
            sq_sum += weight * weight
        norm = math.sqrt(sq_sum) if sq_sum > 0 else 1e-12
        vectors.append(vec)
        norms.append(norm)

    return vectors, norms, idf


def encode_query(query: str, idf_map: dict[int, float], dim: int = 4096) -> tuple[dict[int, float], float]:
    counter: Counter[int] = Counter()
    for token in char_ngrams(query):
        idx = hash_feature(token, dim)
        counter[idx] += 1

    vec: dict[int, float] = {}
    sq_sum = 0.0
    for idx, tf in counter.items():
        weight = (1.0 + math.log(tf)) * idf_map.get(idx, 1.0)
        vec[idx] = weight
        sq_sum += weight * weight
    norm = math.sqrt(sq_sum) if sq_sum > 0 else 1e-12
    return vec, norm


def cosine_sparse(a: dict[int, float], a_norm: float, b: dict[int, float], b_norm: float) -> float:
    if not a or not b:
        return 0.0
    if a_norm <= 0 or b_norm <= 0:
        return 0.0

    if len(a) > len(b):
        a, b = b, a
        a_norm, b_norm = b_norm, a_norm

    dot = 0.0
    for idx, value in a.items():
        dot += value * b.get(idx, 0.0)

    return dot / (a_norm * b_norm)
