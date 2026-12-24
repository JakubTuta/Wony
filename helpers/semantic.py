"""
Semantic memory: local embeddings for long-term cross-session recall.

Uses fastembed with BAAI/bge-small-en-v1.5 (384-dim, ~30 MB, ONNX, no API key).
All data lives in the existing wony.db embeddings table — no second store.

Design:
  - Embeddings are stored as packed float32 BLOBs (struct.pack).
  - Retrieval is brute-force cosine similarity in numpy (fast enough for <100k rows).
  - Embedding calls from conversation/profile are fire-and-forget daemon threads
    so they never block the response path.
"""
import struct
import threading
import time
import typing

import numpy as np

_engine: typing.Any = None
_engine_lock = threading.Lock()
_last_used = 0.0

# bge-small-en-v1.5 truncates at 512 tokens; ~1200 chars stays comfortably
# inside that so nothing handed to it is silently dropped.
_CHUNK_CHARS = 1200


def _get_engine() -> typing.Any:
    global _engine, _last_used
    with _engine_lock:
        _last_used = time.monotonic()
        if _engine is None:
            from fastembed import TextEmbedding
            # CPU on purpose: bge-small embeds in a few ms, and the CUDA provider needs
            # fastembed-gpu. Left on AUTO it tried CUDA and warned on every load.
            _engine = TextEmbedding(
                model_name="BAAI/bge-small-en-v1.5",
                providers=["CPUExecutionProvider"],
            )
        return _engine


def unload_if_idle(idle_seconds: float) -> None:
    """Free the model (about 100 MB) if unused for idle_seconds. A caller in the
    middle of embedding keeps its own reference until it is done."""
    global _engine
    # A load in progress holds the lock: nothing is idle then, so do not wait.
    if not _engine_lock.acquire(blocking=False):
        return
    try:
        if _engine is None or time.monotonic() - _last_used < idle_seconds:
            return
        _engine = None
    finally:
        _engine_lock.release()
    import gc

    gc.collect()


_warming = threading.Lock()


def ready() -> bool:
    """Whether embedding now costs milliseconds rather than a model load."""
    return _engine is not None


def warm() -> None:
    """Load the model in the background, one load at a time. Callers on the reply
    path use ready() and fall back to words until it is loaded."""
    if ready() or not is_available() or not _warming.acquire(blocking=False):
        return

    def load() -> None:
        try:
            _get_engine()
        except Exception:
            return  # left held: a model that cannot load is not retried
        _warming.release()

    threading.Thread(target=load, daemon=True, name="embed-warm").start()


def embed(text: str) -> typing.List[float]:
    """Embed text → 384-dim vector. Lazy-loads the model on first call."""
    return next(iter(_get_engine().embed([text[:_CHUNK_CHARS]]))).tolist()


def _pack(vec: typing.List[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def _unpack(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


def retrieve(
    query: str,
    k: int = 5,
    source_types: typing.Optional[typing.List[str]] = None,
    min_score: float = 0.0,
) -> typing.List[typing.Dict]:
    """
    Return top-k semantically similar items from the embeddings table.

    Each result: {"source_type", "ref_id", "ref_key", "text", "score"}.
    source_types: restrict to specific types ("turn", "fact", "doc").
    min_score: drop anything less similar than this, so "nothing matches" can
    be an answer.
    """
    from helpers.memory_db import all_embeddings, embedding_texts

    rows = all_embeddings(source_types=source_types, with_text=False)
    if not rows:
        return []

    # One matmul over a stacked matrix rather than a per-row Python loop —
    # the loop was the whole cost of recall once the table grew.
    usable: typing.List[typing.Dict] = []
    vectors: typing.List[np.ndarray] = []
    dim: typing.Optional[int] = None
    for row in rows:
        try:
            vec = _unpack(row["vector"])
        except Exception:
            continue
        if dim is None:
            dim = vec.size
        elif vec.size != dim:
            continue  # stale row from a different embedding model
        usable.append(row)
        vectors.append(vec)

    if not usable:
        return []

    matrix = np.stack(vectors)
    query_vec = np.asarray(embed(query), dtype=np.float32)
    if query_vec.size != matrix.shape[1]:
        return []

    norms = np.linalg.norm(matrix, axis=1) * float(np.linalg.norm(query_vec))
    scores = np.divide(
        matrix @ query_vec, norms, out=np.zeros(len(usable), dtype=np.float32), where=norms > 0
    )

    top = [i for i in np.argsort(scores)[::-1][:k] if scores[i] >= min_score]
    texts = embedding_texts([usable[i]["id"] for i in top])
    return [
        {
            "source_type": usable[i]["source_type"],
            "ref_id": usable[i]["ref_id"],
            "ref_key": usable[i]["ref_key"],
            "text": texts.get(usable[i]["id"], ""),
            "score": round(float(scores[i]), 4),
        }
        for i in top
    ]


# ------------------------------------------------------------------ store helpers


def _fire(fn: typing.Callable, *args: typing.Any) -> None:
    """Run a function in a daemon thread (fire-and-forget, never blocks caller)."""
    threading.Thread(target=fn, args=args, daemon=True).start()


def store_turn(turn_id: int, user_text: str, assistant_text: str) -> None:
    """Embed a conversation turn and persist it. Called async from record_turn."""
    def _run() -> None:
        try:
            from helpers.memory_db import upsert_embedding
            text = f"User: {user_text}\nAssistant: {assistant_text}"
            upsert_embedding(
                source_type="turn",
                ref_id=turn_id,
                ref_key=None,
                text=text,
                vector=_pack(embed(text)),
            )
        except Exception:
            pass
    _fire(_run)


def store_fact(key: str, value: str) -> None:
    """Embed a profile fact and persist it. Called async from Profile.set."""
    def _run() -> None:
        try:
            from helpers.memory_db import upsert_embedding
            text = f"{key}: {value}"
            upsert_embedding(
                source_type="fact",
                ref_id=None,
                ref_key=key,
                text=text,
                vector=_pack(embed(text)),
            )
        except Exception:
            pass
    _fire(_run)


def remove_fact(key: str) -> None:
    """Remove a fact's embedding. Called async from Profile.remove."""
    def _run() -> None:
        try:
            from helpers.memory_db import delete_embedding_by_ref
            delete_embedding_by_ref(source_type="fact", ref_key=key)
        except Exception:
            pass
    _fire(_run)


def is_available() -> bool:
    """Return True if fastembed is installed and usable."""
    try:
        import importlib.util
        return importlib.util.find_spec("fastembed") is not None
    except Exception:
        return False
