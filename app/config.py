"""Settings, all from environment variables (see .env.example)."""
import os
from pathlib import Path


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


VAULT_DIR = Path(os.environ.get("VAULT_DIR", "/vault"))
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
DB_PATH = DATA_DIR / "fmv.db"
THUMB_DIR = DATA_DIR / "thumbs"

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://host.docker.internal:11434").rstrip("/")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "nomic-embed-text")
ASK_MODEL = os.environ.get("ASK_MODEL", "qwen3:4b-instruct-2507")
ASK_MODELS = [m.strip() for m in os.environ.get("ASK_MODELS", ASK_MODEL).split(",") if m.strip()]
if ASK_MODEL not in ASK_MODELS:
    ASK_MODELS.insert(0, ASK_MODEL)
OLLAMA_KEEP_ALIVE = os.environ.get("OLLAMA_KEEP_ALIVE", "5m")
EMBED_DIM = _int("EMBED_DIM", 512)          # stored size for models that support shortening (Matryoshka)
EMBED_BATCH = _int("EMBED_BATCH", 32)
ASK_CONTEXT_PASSAGES = _int("ASK_CONTEXT_PASSAGES", 10)

INDEX_WORKERS = max(1, _int("INDEX_WORKERS", 3))
CHUNK_CHARS = _int("CHUNK_CHARS", 1600)

# Access control (see README "Security").
# FMV_PASSWORD empty: no login, everyone who can reach the app has full access (fine on a private LAN).
# FMV_PASSWORD set: everyone must sign in, except clients on TRUSTED_NETWORKS that connect directly
# (requests relayed by a proxy or tunnel, which add forwarding headers, are never treated as trusted).
FMV_PASSWORD = os.environ.get("FMV_PASSWORD", "")
TRUSTED_NETWORKS = [n.strip() for n in os.environ.get("TRUSTED_NETWORKS", "").split(",") if n.strip()]
REMOTE_ASK = os.environ.get("REMOTE_ASK", "true").lower() == "true"
ASK_PER_MINUTE = _int("ASK_PER_MINUTE", 6)
LOGIN_ATTEMPTS = _int("LOGIN_ATTEMPTS", 10)          # failed sign-ins allowed per address per 15 minutes
SESSION_DAYS = _int("SESSION_DAYS", 30)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
