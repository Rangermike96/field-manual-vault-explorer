"""Thin client for the existing Ollama container."""
import json

import httpx
import numpy as np

from . import config

_client = httpx.Client(base_url=config.OLLAMA_URL, timeout=httpx.Timeout(300, connect=5))
_aclient = None


def _shrink(vecs: np.ndarray) -> np.ndarray:
    """nomic-embed-text v1.5 Matryoshka truncation: layer-norm, cut to EMBED_DIM, renormalise.
    Returned as int8 for compact storage (about 0.5 KB per chunk at 512 dims)."""
    v = vecs.astype(np.float32)
    if v.shape[1] > config.EMBED_DIM:
        mu = v.mean(axis=1, keepdims=True)
        sd = v.std(axis=1, keepdims=True) + 1e-6
        v = ((v - mu) / sd)[:, : config.EMBED_DIM]
    v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9
    return np.clip(np.round(v * 127), -127, 127).astype(np.int8)


def embed(texts, query=False) -> np.ndarray:
    prefix = "search_query: " if query else "search_document: "
    r = _client.post("/api/embed", json={
        "model": config.EMBED_MODEL,
        "input": [prefix + t for t in texts],
        "truncate": True,
        "keep_alive": config.OLLAMA_KEEP_ALIVE,
    })
    r.raise_for_status()
    return _shrink(np.array(r.json()["embeddings"], dtype=np.float32))


_avail = {"at": 0.0, "value": None}


def available(max_age: float = 30) -> dict:
    """Is Ollama up, and which configured models does it have? Cached for `max_age` seconds."""
    import time
    if _avail["value"] is not None and time.time() - _avail["at"] < max_age:
        return _avail["value"]
    _avail["value"], _avail["at"] = _check(), time.time()
    return _avail["value"]


def _check() -> dict:
    try:
        r = _client.get("/api/tags", timeout=3)
        r.raise_for_status()
        names = {m["name"] for m in r.json().get("models", [])}
        has = lambda m: m in names or f"{m}:latest" in names
        return {"ok": True, "embed": has(config.EMBED_MODEL), "ask": [m for m in config.ASK_MODELS if has(m)]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "embed": False, "ask": []}


async def chat_stream(model, messages):
    global _aclient
    if _aclient is None:
        _aclient = httpx.AsyncClient(base_url=config.OLLAMA_URL, timeout=httpx.Timeout(300, connect=5))
    body = {"model": model, "messages": messages, "stream": True, "keep_alive": config.OLLAMA_KEEP_ALIVE,
            "options": {"temperature": 0.2, "num_ctx": 8192}}
    async with _aclient.stream("POST", "/api/chat", json=body) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if not line:
                continue
            msg = json.loads(line)
            if msg.get("error"):
                raise RuntimeError(msg["error"])
            piece = msg.get("message", {}).get("content", "")
            if piece:
                yield piece
            if msg.get("done"):
                break
