"""Local BGE cross-encoder. No request-time downloads or external query upload."""
from __future__ import annotations

from functools import lru_cache
import math
import os
from pathlib import Path
import threading
import time
from .book_relevance import formal_question, query_terms, requested_domains


MODEL_NAME = 'BAAI/bge-reranker-base'
DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[2] / 'memory_store' / 'models' / 'bge-reranker-base'
_LOCK = threading.Lock()


def semantic_query(question: str) -> str:
    question = formal_question(question)
    terms, _, topics = query_terms(question)
    # Translate modern intent into the vocabulary of the requested system.
    # Mixing 官印/官禄 into a Qimen job question distorted a local hard-negative
    # canary; keep its concrete 开门/日干 frame instead.
    if requested_domains(question) == {'qimen'} and topics == ['事业']:
        terms = ['求职', '开门', '日干', '值符', '旺衰']
    return question + ('；相关术语：' + '、'.join(terms) if terms else '')


@lru_cache(maxsize=1)
def _load_model(directory: str):
    import onnxruntime as ort
    from tokenizers import Tokenizer
    root = Path(directory)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    session = ort.InferenceSession(str(root / 'onnx' / 'model.onnx'), sess_options=options, providers=['CPUExecutionProvider'])
    tokenizer = Tokenizer.from_file(str(root / 'tokenizer.json'))
    tokenizer.enable_truncation(max_length=512)
    tokenizer.enable_padding(pad_id=1, pad_token='<pad>')
    return session, tokenizer


def semantic_scores(query: str, passages: list[str]) -> tuple[list[float] | None, dict]:
    status = {'model': MODEL_NAME, 'status': 'disabled', 'candidate_count': len(passages)}
    if os.getenv('DESTINY_BOOK_RERANK_ENABLED', 'true').lower() in {'0','false','off','no'}:
        return None, status
    directory = Path(os.getenv('DESTINY_BOOK_RERANK_MODEL_DIR', str(DEFAULT_MODEL_DIR)))
    if not all((directory / name).is_file() for name in ('onnx/model.onnx', 'tokenizer.json')):
        return None, {**status, 'status': 'unavailable', 'reason': 'local_model_missing'}
    if not passages:
        return [], {**status, 'status': 'used', 'duration_ms': 0}
    start = time.perf_counter()
    try:
        import numpy as np
        with _LOCK:
            session, tokenizer = _load_model(str(directory.resolve()))
            scores = []
            names = {item.name for item in session.get_inputs()}
            # Small sequential batches and two CPU threads keep memory bounded.
            for offset in range(0, len(passages), 2):
                encoded = tokenizer.encode_batch([(semantic_query(query)[:1600], text) for text in passages[offset:offset + 2]])
                values = {'input_ids': [item.ids for item in encoded], 'attention_mask': [item.attention_mask for item in encoded], 'token_type_ids': [item.type_ids for item in encoded]}
                feed = {name: np.asarray(values[name], dtype=np.int64) for name in names}
                output = session.run(None, feed)[0]
                scores.extend(float(value) for value in output.reshape(-1))
        if len(scores) != len(passages) or not all(math.isfinite(value) for value in scores):
            raise ValueError('invalid_reranker_output')
        return scores, {**status, 'status': 'used', 'duration_ms': round((time.perf_counter() - start) * 1000)}
    except Exception as exc:
        # Do not leak model paths or user content through diagnostic errors.
        return None, {**status, 'status': 'failed', 'reason': type(exc).__name__}
