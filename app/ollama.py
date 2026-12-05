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
        "model": resolve(config.EMBED_MODEL) or config.EMBED_MODEL,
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


_tags = {"at": 0.0, "names": []}


def models(max_age: float = 60) -> list:
    """Model names Ollama has, cached briefly."""
    import time
    if time.time() - _tags["at"] > max_age:
        try:
            r = _client.get("/api/tags", timeout=3)
            r.raise_for_status()
            _tags["names"] = [m["name"] for m in r.json().get("models", [])]
        except Exception:  # noqa: BLE001
            _tags["names"] = []
        _tags["at"] = time.time()
    return _tags["names"]


def resolve(name: str):
    """The installed model a configured name refers to: an exact match, name:latest, or the only
    installed tag that starts with it (so qwen3:4b-instruct-2507 finds qwen3:4b-instruct-2507-q4_K_M)."""
    names = models()
    if not names:
        return name                      # Ollama unreachable: let the request report the error
    if name in names:
        return name
    if f"{name}:latest" in names:
        return f"{name}:latest"
    starts = [n for n in names if n.startswith(name)]
    return starts[0] if len(starts) == 1 else None


def _check() -> dict:
    names = models(max_age=0)
    if not names:
        try:
            _client.get("/api/tags", timeout=3).raise_for_status()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e), "embed": False, "ask": []}
    return {"ok": True, "embed": resolve(config.EMBED_MODEL) is not None,
            "ask": [m for m in config.ASK_MODELS if resolve(m)]}


async def chat_stream(model, messages):
    global _aclient
    if _aclient is None:
        _aclient = httpx.AsyncClient(base_url=config.OLLAMA_URL, timeout=httpx.Timeout(300, connect=5))
    real = resolve(model)
    if real is None:
        have = ", ".join(n for n in models() if "embed" not in n) or "none"
        raise RuntimeError(f"Ollama has no model named '{model}'. Set ASK_MODEL to one of: {have}")
    body = {"model": real, "messages": messages, "stream": True, "keep_alive": config.OLLAMA_KEEP_ALIVE,
            "options": {"temperature": 0.2, "num_ctx": 8192}}
    async with _aclient.stream("POST", "/api/chat", json=body) as r:
        if r.status_code >= 400:
            detail = (await r.aread()).decode("utf-8", "replace")[:300]
            raise RuntimeError(f"Ollama answered {r.status_code}: {detail}")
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
