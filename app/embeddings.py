"""Embedding models: how each one expects its text, how its vectors are stored, and a record of
which model built the stored vectors so they are never mixed with vectors from another model.

Vectors from two different models (or two versions of one) are not comparable: a search would
quietly return poor matches. So the database remembers the model, its Ollama digest and the stored
dimension, meaning search is switched off when the configured model no longer matches, and only an
explicit "Rebuild meaning search" from the Index page deletes the old vectors.
"""
import logging
import time

import numpy as np

from . import config, db, ollama

log = logging.getLogger("fmv.embeddings")

# name prefix, query prefix, document prefix, supports Matryoshka truncation, layer-norm before truncating
PROFILES = [
    ("nomic-embed-text", "search_query: ", "search_document: ", True, True),
    ("qwen3-embedding", "Instruct: Given a question, retrieve passages from military manuals that answer it\nQuery: ",
     "", True, False),
    ("mxbai-embed-large", "Represent this sentence for searching relevant passages: ", "", True, False),
    ("snowflake-arctic-embed2", "query: ", "", True, False),
    ("snowflake-arctic-embed", "Represent this sentence for searching relevant passages: ", "", False, False),
    ("embeddinggemma", "task: search result | query: ", "title: none | text: ", True, False),
    ("all-minilm", "", "", False, False),
    ("bge-m3", "", "", False, False),
]
DEFAULT_DIM = 512


def profile(model: str):
    base = model.split("/")[-1]
    for p in PROFILES:
        if base.startswith(p[0]):
            return p
    return ("", "", "", False, False)


def target_dim(model: str, native: int) -> int:
    """Stored size: Matryoshka models are cut to EMBED_DIM (default 512); others keep their own size."""
    if profile(model)[3]:
        return min(config.EMBED_DIM or DEFAULT_DIM, native)
    return native


def _to_int8(raw: np.ndarray, model: str) -> np.ndarray:
    _, _, _, mrl, layernorm = profile(model)
    v = raw.astype(np.float32)
    dim = target_dim(model, v.shape[1])
    if v.shape[1] > dim:
        if layernorm:
            v = (v - v.mean(axis=1, keepdims=True)) / (v.std(axis=1, keepdims=True) + 1e-6)
        v = v[:, :dim]
    v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9
    return np.clip(np.round(v * 127), -127, 127).astype(np.int8)


def _model() -> str:
    return ollama.resolve(config.EMBED_MODEL) or config.EMBED_MODEL


def embed_documents(texts):
    model = _model()
    return _to_int8(ollama.embed_raw(model, [profile(model)[2] + t for t in texts]), model)


def embed_query(text):
    model = _model()
    return _to_int8(ollama.embed_raw(model, [profile(model)[1] + text]), model)[0]


# ---------------------------------------------------------------- fingerprint

_probe = {}          # (model, digest) -> native dimension
_state = {"at": 0.0, "value": None}


def current():
    """The configured model as Ollama has it now: name, digest and the dimension it would store."""
    model = ollama.resolve(config.EMBED_MODEL)
    if model is None:
        return None
    digest = ollama.digest(model)
    key = (model, digest)
    if key not in _probe:
        _probe[key] = ollama.embed_raw(model, ["dimension check"]).shape[1]
    return {"model": model, "digest": digest, "dim": target_dim(model, _probe[key])}


def stored():
    m = db.meta_get("embed_model")
    if not m:
        return None
    return {"model": m, "digest": db.meta_get("embed_digest", ""), "dim": int(db.meta_get("embed_dim", "0") or 0)}


def record(fp):
    db.meta_set("embed_model", fp["model"])
    db.meta_set("embed_digest", fp["digest"] or "")
    db.meta_set("embed_dim", fp["dim"])
    invalidate()


def forget():
    for k in ("embed_model", "embed_digest", "embed_dim"):
        db.get().execute("DELETE FROM meta WHERE key=?", (k,))
    db.get().commit()
    invalidate()


def invalidate():
    _state["value"] = None


def _same_model(a, b):
    strip = lambda n: n[:-7] if n.endswith(":latest") else n
    return strip(a) == strip(b)


def state(max_age: float = 30) -> dict:
    """ok | empty | mismatch | changed | unknown, with what is stored and what is configured."""
    if _state["value"] is not None and time.time() - _state["at"] < max_age:
        return _state["value"]
    st = _compute()
    _state["value"], _state["at"] = st, time.time()
    return st


def _compute() -> dict:
    count = db.vec_count()
    have = stored()
    try:
        cur = current()
    except Exception as e:  # noqa: BLE001
        log.warning("embedding model check failed: %s", e)
        cur = None
    out = {"stored": have, "current": cur, "vectors": count}
    if count == 0:
        return {**out, "state": "empty"}
    table_dim = db.vec_dim()
    if have is None:
        # Vectors from a version that did not record its model. Those versions only ever built
        # vectors with nomic-embed-text, so that is what they are recorded as.
        if cur is not None and cur["model"].startswith("nomic-embed-text") and table_dim == cur["dim"]:
            have = cur
        else:
            have = {"model": "nomic-embed-text", "digest": "", "dim": table_dim or 0}
        record(have)
        out["stored"] = have
        log.info("recorded existing vectors as built with %s (%d dims)", have["model"], have["dim"])
    if cur is None:
        return {**out, "state": "unknown",
                "message": f"Ollama is unreachable or has no '{config.EMBED_MODEL}', so meaning search is off."}
    if have is None or not _same_model(have["model"], cur["model"]) or have["dim"] != cur["dim"] or table_dim != cur["dim"]:
        built = f"{have['model']} ({have['dim']} dimensions)" if have else f"an unrecorded model ({table_dim} dimensions)"
        return {**out, "state": "mismatch",
                "message": f"The stored meaning vectors were built with {built}, but EMBED_MODEL is now "
                           f"{cur['model']} ({cur['dim']} dimensions). Meaning search is off until you either set "
                           f"EMBED_MODEL back, or rebuild meaning search with the new model."}
    if have["digest"] and cur["digest"] and have["digest"] != cur["digest"]:
        return {**out, "state": "changed",
                "message": f"{cur['model']} in Ollama is a different version from the one that built the stored "
                           f"vectors (it was updated or re-pulled). Meaning search is off until you either accept "
                           f"the new version, if you know the update did not change its output, or rebuild."}
    return {**out, "state": "ok"}
