"""SQLite storage: catalog, page text + FTS5 keyword index, sqlite-vec vectors."""
import sqlite3
import threading

import sqlite_vec

from . import config

_local = threading.local()

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS pubs(
  id TEXT PRIMARY KEY, designation TEXT, title TEXT, edition_date TEXT, year INTEGER,
  status TEXT, collection TEXT, branch TEXT, pub_type TEXT, family TEXT, grp TEXT,
  pdf_path TEXT, epub_path TEXT, md_path TEXT,
  sha_pdf TEXT, sha_epub TEXT, sha_md TEXT,
  cited_by INTEGER DEFAULT 0,
  pages INTEGER,               -- PDF page count, once text-indexed
  text_sha TEXT,               -- sha_pdf the stored page text came from
  vec_sha TEXT,                -- sha_pdf the stored vectors came from
  text_error TEXT
);
CREATE INDEX IF NOT EXISTS pubs_desig ON pubs(designation);
CREATE INDEX IF NOT EXISTS pubs_family ON pubs(family, grp);

CREATE VIRTUAL TABLE IF NOT EXISTS pubs_fts USING fts5(
  id UNINDEXED, designation, title, tokenize='unicode61 remove_diacritics 2');

CREATE TABLE IF NOT EXISTS pages(
  rowid INTEGER PRIMARY KEY, pub_id TEXT NOT NULL, page INTEGER NOT NULL,
  section TEXT, text TEXT);
CREATE INDEX IF NOT EXISTS pages_pub ON pages(pub_id, page);

CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
  text, section, content='pages', content_rowid='rowid',
  tokenize='porter unicode61 remove_diacritics 2');

CREATE TABLE IF NOT EXISTS chunks(
  rowid INTEGER PRIMARY KEY, page_rowid INTEGER NOT NULL, pub_id TEXT NOT NULL,
  start INTEGER, stop INTEGER);
CREATE INDEX IF NOT EXISTS chunks_pub ON chunks(pub_id);
CREATE INDEX IF NOT EXISTS chunks_page ON chunks(page_rowid);

CREATE TABLE IF NOT EXISTS edges(
  src TEXT, cited TEXT, target TEXT, mentions INTEGER);
CREATE INDEX IF NOT EXISTS edges_src ON edges(src);
CREATE INDEX IF NOT EXISTS edges_target ON edges(target);

CREATE TABLE IF NOT EXISTS designations(
  designation TEXT PRIMARY KEY, title TEXT, held INTEGER, cited_by INTEGER);
"""


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(config.DB_PATH, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.enable_load_extension(True)
    sqlite_vec.load(con)
    con.enable_load_extension(False)
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA cache_size=-32000")      # 32 MB page cache per connection
    con.execute("PRAGMA mmap_size=0")
    return con


def get() -> sqlite3.Connection:
    """One connection per thread."""
    con = getattr(_local, "con", None)
    if con is None:
        con = _local.con = connect()
    return con


def init():
    import os
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        config.THUMB_DIR.mkdir(parents=True, exist_ok=True)
        probe = config.DATA_DIR / ".write-test"
        probe.write_text("ok")
        probe.unlink()
    except OSError as e:
        raise SystemExit(
            f"Cannot write to the data folder {config.DATA_DIR} ({e}). The container runs as user "
            f"{os.getuid()}:{os.getgid()}; make APPDATA_PATH on the host owned by that user "
            f"(for example: sudo chown {os.getuid()}:{os.getgid()} <APPDATA_PATH>), or set PUID/PGID in .env "
            f"to the folder's owner.") from e
    con = connect()
    con.executescript(SCHEMA)
    con.commit()
    con.close()


def meta_get(key, default=None):
    row = get().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def meta_set(key, value):
    con = get()
    con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)))
    con.commit()


# The vector table is created when the first vectors are stored, sized for the embedding model in use.

def vec_dim():
    row = get().execute("SELECT sql FROM sqlite_master WHERE name='vec_chunks'").fetchone()
    if not row:
        return None
    import re
    m = re.search(r"\[(\d+)\]", row[0])
    return int(m.group(1)) if m else None


def vec_count():
    if vec_dim() is None:
        return 0
    return get().execute("SELECT COUNT(*) FROM vec_chunks").fetchone()[0]


def ensure_vec(dim: int):
    have = vec_dim()
    if have is None:
        get().execute(f"CREATE VIRTUAL TABLE vec_chunks USING vec0(embedding int8[{int(dim)}] distance_metric=cosine, "
                      f"status text, family text)")
        get().commit()
    elif have != dim:
        raise RuntimeError(f"stored vectors have {have} dimensions, the model gives {dim}")


def drop_vec():
    con = get()
    con.execute("DROP TABLE IF EXISTS vec_chunks")
    con.execute("UPDATE pubs SET vec_sha=NULL")
    con.commit()
