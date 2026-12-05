"""Stand-in for Ollama during development: hashed bag-of-words embeddings and a canned streaming answer.

Run with:  uvicorn tools.fake_ollama:app --port 11434
Then start the app with OLLAMA_URL=http://127.0.0.1:11434. Search ranking from these vectors is meaningless;
it only exercises the code paths."""
import hashlib
import json
import re

import numpy as np
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

app = FastAPI()


def vec(t):
    v = np.zeros(768, np.float32)
    for w in re.findall(r"[a-z]{3,}", t.lower()):
        h = int(hashlib.md5(w[:6].encode()).hexdigest(), 16)
        v[h % 768] += 1 if (h >> 10) & 1 else -1
    n = np.linalg.norm(v)
    return (v / n if n else v + 1 / 768 ** .5).tolist()


@app.get("/api/tags")
def tags():
    return {"models": [{"name": "nomic-embed-text:latest"}, {"name": "qwen3:4b-instruct-2507"}]}


@app.post("/api/embed")
async def embed(req: Request):
    b = await req.json()
    return {"embeddings": [vec(t) for t in b["input"]]}


@app.post("/api/chat")
async def chat(req: Request):
    async def gen():
        for w in "Balloon companies operate observation balloons to adjust artillery fire [1]. The AFDP describes operations [2].".split(" "):
            yield json.dumps({"message": {"content": w + " "}, "done": False}) + "\n"
        yield json.dumps({"done": True}) + "\n"
    return StreamingResponse(gen(), media_type="application/x-ndjson")
