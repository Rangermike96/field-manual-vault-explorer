"""Thin client for the existing Ollama container."""
import json

import httpx
import numpy as np

from . import config

_client = httpx.Client(base_url=config.OLLAMA_URL, timeout=httpx.Timeout(300, connect=5))
_aclient = None


def embed_raw(model: str, inputs) -> np.ndarray:
    """Float vectors exactly as the model returns them; app.embeddings decides how they are stored."""
    r = _client.post("/api/embed", json={"model": model, "input": list(inputs), "truncate": True,
                                         "keep_alive": config.OLLAMA_KEEP_ALIVE})
    if r.status_code >= 400:
        raise RuntimeError(f"Ollama answered {r.status_code}: {r.text[:300]}")
    return np.array(r.json()["embeddings"], dtype=np.float32)


_avail = {"at": 0.0, "value": None}


def available(max_age: float = 30) -> dict:
    """Is Ollama up, and which configured models does it have? Cached for `max_age` seconds."""
    import time
    if _avail["value"] is not None and time.time() - _avail["at"] < max_age:
        return _avail["value"]
    _avail["value"], _avail["at"] = _check(), time.time()
    return _avail["value"]


_tags = {"at": 0.0, "models": {}}


def _refresh(max_age):
    import time
    if time.time() - _tags["at"] > max_age:
        try:
            r = _client.get("/api/tags", timeout=3)
            r.raise_for_status()
            _tags["models"] = {m["name"]: m.get("digest", "") for m in r.json().get("models", [])}
        except Exception:  # noqa: BLE001
            _tags["models"] = {}
        _tags["at"] = time.time()
    return _tags["models"]


def models(max_age: float = 60) -> list:
    """Model names Ollama has, cached briefly."""
    return list(_refresh(max_age))


def digest(name: str) -> str:
    """Ollama's content digest for an installed model; it changes when the model is updated."""
    return _refresh(60).get(name, "")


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
