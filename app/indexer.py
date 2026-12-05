"""Background indexing: PDF page text -> keyword index, then chunks -> vectors via Ollama.

One job runs at a time. Text extraction uses a small process pool at low CPU priority;
embedding is a single loop that sends batches to Ollama. Both stop between publications
when paused or cancelled, and pick up where they left off on the next run.
"""
import logging
import multiprocessing as mp
import os
import re
import threading
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool

from . import catalog, config, db, embeddings, ollama, vaultfs

log = logging.getLogger("fmv.indexer")

# ---------------------------------------------------------------- worker side

def _worker_init():
    try:
        os.nice(10)
    except OSError:
        pass


def _clean(t: str) -> str:
    # PDFium marks a hyphen at a line break with \x02: join those words, then drop other control characters
    t = re.sub(r"\x02\r?\n?", "", t)
    t = t.replace("\u00ad", "")
    t = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", t)
    t = re.sub(r"(\w)-\n(\w)", r"\1\2", t)          # re-join hyphenated line breaks
    t = re.sub(r"[ \t ]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def extract(pub_id: str, pdf_path: str):
    """Runs in a worker process. Returns page texts, sections from the PDF outline, and a cover image."""
    import io
    try:
        doc = vaultfs.open_pdf(pdf_path)
    except Exception as e:  # noqa: BLE001
        return {"id": pub_id, "error": f"open: {e}"}
    try:
        count = len(doc)
        heads = {}
        try:
            for bm in doc.get_toc(max_depth=4):
                dest = bm.get_dest()
                idx = dest.get_index() if dest else None
                if idx is not None and bm.level <= 1:
                    heads.setdefault(idx, []).append((bm.level + 1, " ".join((bm.get_title() or "").split())))
        except Exception:  # noqa: BLE001  (damaged outlines are common in scans)
            heads = {}
        pages, l1, l2 = [], "", ""
        for i in range(count):
            for lvl, title in heads.get(i, []):
                if lvl == 1:
                    l1, l2 = title, ""
                else:
                    l2 = title
            text = ""
            try:
                page = doc[i]
                tp = page.get_textpage()
                text = _clean(tp.get_text_bounded().replace("\r\n", "\n").replace("\r", "\n"))
                tp.close()
                page.close()
            except Exception:  # noqa: BLE001
                pass
            section = f"{l1} › {l2}" if l1 and l2 else (l1 or l2)
            if text:
                pages.append((i + 1, section[:300], text))
        cover = None
        try:
            pg = doc[0]
            img = pg.render(scale=240 / max(pg.get_width(), 1)).to_pil().convert("RGB")
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=70, optimize=True)
            cover = buf.getvalue()
            pg.close()
        except Exception:  # noqa: BLE001
            pass
        return {"id": pub_id, "pages": pages, "count": count, "cover": cover}
    finally:
        doc.close()


def chunk_spans(text: str, size: int):
    """Split page text into spans of at most `size` chars, breaking at paragraphs, then sentences."""
    if len(text) <= size:
        return [(0, len(text))]
    spans, start = [], 0
    while start < len(text):
        stop = min(start + size, len(text))
        if stop < len(text):
            window = text[start:stop]
            cut = max(window.rfind("\n\n"), window.rfind(". "), window.rfind("\n"))
            if cut > size * 0.5:
                stop = start + cut + 1
        spans.append((start, stop))
        start = stop
    return spans


# ---------------------------------------------------------------- job runner

class Runner:
    def __init__(self):
        self.lock = threading.Lock()
        self.queue = []
        self.status = {"state": "idle", "step": None, "scope": None, "done": 0, "total": 0,
                       "current": "", "started": None, "errors": [], "message": ""}
        self._pause = threading.Event()
        self._cancel = threading.Event()
        self._thread = None
        self.current = None

    # public API -------------------------------------------------------------
    def _save(self):
        """Remember unfinished jobs so a container restart picks them up again."""
        import json
        jobs = ([self.current] if self.current else []) + list(self.queue)
        db.meta_set("index_queue", json.dumps(jobs))

    def resume_saved(self):
        import json
        try:
            jobs = json.loads(db.meta_get("index_queue", "[]"))
        except ValueError:
            jobs = []
        for j in jobs:
            log.info("resuming indexing job: %s %s", j.get("scope"), j.get("steps"))
            self.submit(j.get("scope") or "all", j.get("steps") or ["text", "vectors"])

    def submit(self, scope, steps=("text", "vectors")):
        with self.lock:
            self.queue.append({"scope": scope, "steps": list(steps)})
            self._save()
            if not self._thread or not self._thread.is_alive():
                self._cancel.clear()
                self._thread = threading.Thread(target=self._run, daemon=True, name="indexer")
                self._thread.start()

    def pause(self):
        self._pause.set()
        self.status["state"] = "paused"

    def resume(self):
        self._pause.clear()
        if self.status["state"] == "paused":
            self.status["state"] = "running"

    def cancel(self):
        with self.lock:
            self.queue.clear()
            self.current = None
            self._save()
        self._cancel.set()
        self._pause.clear()

    # internals --------------------------------------------------------------
    def _wait(self):
        while self._pause.is_set() and not self._cancel.is_set():
            time.sleep(0.5)
        return not self._cancel.is_set()

    def _run(self):
        while True:
            with self.lock:
                if not self.queue:
                    self.current = None
                    self._save()
                    self.status.update(state="idle", step=None, current="")
                    return
                job = self.queue.pop(0)
                self.current = job
                self._save()
            self._cancel.clear()
            for step in job["steps"]:
                if self._cancel.is_set():
                    break
                self.status.update(state="running", step=step, scope=job["scope"], done=0, total=0,
                                   started=time.time(), current="", message="")
                try:
                    (self._text if step == "text" else self._vectors)(job["scope"])
                except Exception as e:  # noqa: BLE001
                    log.exception("job step %s failed", step)
                    self.status["message"] = f"{step} stopped: {e}"
                    self.status["errors"] = (self.status["errors"] + [str(e)])[-20:]
                    break

    @staticmethod
    def _scope_sql(scope):
        if scope in (None, "", "all"):
            return "", ()
        return " AND family=?", (scope,)

    def _text(self, scope):
        con = db.get()
        where, args = self._scope_sql(scope)
        todo = [dict(r) for r in con.execute(
            f"SELECT id, designation, pdf_path, sha_pdf FROM pubs WHERE (text_sha IS NULL OR text_sha != sha_pdf) "
            f"AND text_error IS NULL{where} ORDER BY family, grp, id", args)]
        todo = [p for p in todo if vaultfs.zip_exists(p["pdf_path"])]
        self.status["total"] = len(todo)
        pending = list(reversed(todo))
        solo = []        # publications in flight when a worker died; retried one at a time to find the culprit
        while (pending or solo) and not self._cancel.is_set():
            if solo:
                p = solo.pop()
                if self._run_pool(con, [p], 1):
                    self._fail(con, p, "the PDF reader crashed on this file (it may be damaged, "
                                       "or too large for the container's memory limit)")
            else:
                solo.extend(self._run_pool(con, pending, config.INDEX_WORKERS))

    def _fail(self, con, p, msg):
        con.execute("UPDATE pubs SET text_error=? WHERE id=?", (msg, p["id"]))
        con.commit()
        self.status["errors"] = (self.status["errors"] + [f"{p['designation']}: {msg}"])[-20:]
        self.status["done"] += 1

    def _run_pool(self, con, pending, workers):
        """Extract text for publications popped from `pending`. Returns the publications that were in
        flight if a worker process died (which breaks the pool); an empty list when done or cancelled."""
        big = 400 * 1024 * 1024     # PDFs this large are parsed one at a time to respect the memory cap

        def size(p):
            try:
                return vaultfs.entry(p["pdf_path"]).size
            except Exception:  # noqa: BLE001
                return 0

        ctx = mp.get_context("spawn")
        futures = {}
        with ProcessPoolExecutor(max_workers=workers, mp_context=ctx, initializer=_worker_init) as pool:
            def feed():
                while pending and len(futures) < workers:
                    p = pending[-1]
                    if "size" not in p:
                        p["size"] = size(p)
                    if p["size"] > big and futures:
                        return              # wait for the pool to drain, then run it alone
                    if any(q["size"] > big for q in futures.values()):
                        return
                    pending.pop()
                    futures[pool.submit(extract, p["id"], p["pdf_path"])] = p

            try:
                feed()
                while futures:
                    done = next(as_completed(list(futures)))
                    p = futures.pop(done)
                    try:
                        res = done.result()
                    except BrokenProcessPool:
                        return [p, *futures.values()]
                    try:
                        self._store_text(con, p, res)
                    except Exception as e:  # noqa: BLE001
                        self.status["errors"] = (self.status["errors"] + [f"{p['designation']}: {e}"])[-20:]
                    self.status["done"] += 1
                    self.status["current"] = p["designation"]
                    if not self._wait():
                        for f in futures:
                            f.cancel()
                        return []
                    feed()
            except BrokenProcessPool:
                return list(futures.values())
        return []

    def _store_text(self, con, p, res):
        if res.get("error"):
            con.execute("UPDATE pubs SET text_error=? WHERE id=?", (res["error"], p["id"]))
            con.commit()
            raise RuntimeError(res["error"])     # reported in the run's error list
        catalog.remove_pub_index(con, p["id"])
        for page, section, text in res["pages"]:
            cur = con.execute("INSERT INTO pages(pub_id,page,section,text) VALUES(?,?,?,?)",
                              (p["id"], page, section, text))
            rid = cur.lastrowid
            con.execute("INSERT INTO pages_fts(rowid,text,section) VALUES(?,?,?)", (rid, text, section))
            if len(text) >= 80:
                con.executemany("INSERT INTO chunks(page_rowid,pub_id,start,stop) VALUES(?,?,?,?)",
                                [(rid, p["id"], a, b) for a, b in chunk_spans(text, config.CHUNK_CHARS)])
        con.execute("UPDATE pubs SET pages=?, text_sha=?, text_error=NULL WHERE id=?",
                    (res["count"], p["sha_pdf"], p["id"]))
        con.commit()
        if res.get("cover"):
            d = config.THUMB_DIR / p["id"]
            d.mkdir(parents=True, exist_ok=True)
            (d / "cover.jpg").write_bytes(res["cover"])

    def _vectors(self, scope):
        # Ollama may still be starting (after a server reboot, for example): wait up to 15 minutes.
        deadline = time.time() + 900
        while not ollama.available(max_age=0).get("embed"):
            if time.time() > deadline or self._cancel.is_set():
                raise RuntimeError(f"Ollama at {config.OLLAMA_URL} is unreachable or has no '{config.EMBED_MODEL}'")
            self.status["message"] = f"Waiting for Ollama at {config.OLLAMA_URL}…"
            time.sleep(30)
        self.status["message"] = ""
        embeddings.invalidate()
        st = embeddings.state(max_age=0)
        if st["state"] in ("mismatch", "changed"):
            raise RuntimeError(st["message"])
        fp = st["current"]
        db.ensure_vec(fp["dim"])
        if st["state"] == "empty":
            embeddings.record(fp)
        con = db.get()
        where, args = self._scope_sql(scope)
        todo = [dict(r) for r in con.execute(
            f"SELECT id, designation, title, status, family, sha_pdf FROM pubs WHERE text_sha = sha_pdf "
            f"AND (vec_sha IS NULL OR vec_sha != sha_pdf){where} ORDER BY family, grp, id", args)]
        self.status["total"] = len(todo)
        for p in todo:
            if not self._wait():
                return
            self.status["current"] = p["designation"]
            ids = [r[0] for r in con.execute("SELECT rowid FROM chunks WHERE pub_id=?", (p["id"],))]
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                con.execute(f"DELETE FROM vec_chunks WHERE rowid IN ({','.join('?' * len(part))})", part)
            rows = con.execute(
                "SELECT c.rowid, substr(pg.text, c.start + 1, c.stop - c.start) AS t, pg.section "
                "FROM chunks c JOIN pages pg ON pg.rowid = c.page_rowid WHERE c.pub_id=? ORDER BY c.rowid",
                (p["id"],)).fetchall()
            head = f"{p['designation']} {p['title']}"[:160]
            for i in range(0, len(rows), config.EMBED_BATCH):
                batch = rows[i:i + config.EMBED_BATCH]
                texts = [f"{head}. {r['section'] or ''}\n{r['t']}" for r in batch]
                vecs = embeddings.embed_documents(texts)
                con.executemany(
                    "INSERT INTO vec_chunks(rowid, embedding, status, family) VALUES(?, vec_int8(?), ?, ?)",
                    [(r["rowid"], v.tobytes(), p["status"], p["family"]) for r, v in zip(batch, vecs)])
                if self._cancel.is_set():
                    con.rollback()
                    return
            con.execute("UPDATE pubs SET vec_sha=? WHERE id=?", (p["sha_pdf"], p["id"]))
            con.commit()
            self.status["done"] += 1


runner = Runner()


def coverage():
    """Per-family counts for the index status panel."""
    con = db.get()
    rows = con.execute(
        """SELECT family, COUNT(*) n,
                  SUM(text_sha IS NOT NULL AND text_sha = sha_pdf) text,
                  SUM(vec_sha IS NOT NULL AND vec_sha = sha_pdf) vec,
                  SUM(text_error IS NOT NULL) errors
           FROM pubs GROUP BY family ORDER BY n DESC""").fetchall()
    zips = {}
    present = {}
    for fam, pp in con.execute("SELECT family, pdf_path FROM pubs"):
        rel = pp.partition(".zip/")[0]
        if rel not in zips:
            zips[rel] = (config.VAULT_DIR / (rel + ".zip")).exists()
        present[fam] = present.get(fam, 0) + (1 if zips[rel] else 0)
    return [{**dict(r), "present": present.get(r["family"], 0)} for r in rows]
