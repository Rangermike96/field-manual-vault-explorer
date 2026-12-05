"""fmv-explorer: browse, search, read and download the T.REX ARMS Field Manual Vault."""
import asyncio
import collections
import hashlib
import hmac
import ipaddress
import json
import logging
import mimetypes
import re
import secrets
import threading
import time
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import catalog, config, db, embeddings, indexer, ollama, search, vaultfs

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("fmv")
logging.getLogger("httpx").setLevel(logging.WARNING)    # one line per Ollama request is noise

app = FastAPI(title="fmv-explorer", docs_url=None, redoc_url=None)
mimetypes.add_type("application/epub+zip", ".epub")
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("application/wasm", ".wasm")


@app.on_event("startup")
def _startup():
    db.init()
    try:
        catalog.load()
    except Exception:  # noqa: BLE001
        log.exception("catalog load failed")
    indexer.runner.resume_saved()


# ---------------------------------------------------------------- access control

FORWARD_HEADERS = ("cf-connecting-ip", "x-forwarded-for", "x-real-ip", "forwarded")
_nets = []
for n in config.TRUSTED_NETWORKS:
    try:
        _nets.append(ipaddress.ip_network(n, strict=False))
    except ValueError:
        log.error("TRUSTED_NETWORKS: %r is not a valid address or network; ignored", n)
_secret = None


def _session_secret() -> bytes:
    """Random key kept in the data folder; session cookies are signed with it."""
    global _secret
    if _secret is None:
        path = config.DATA_DIR / ".session-key"
        if not path.exists():
            path.write_bytes(secrets.token_bytes(32))
            path.chmod(0o600)
        _secret = path.read_bytes()
    return _secret


def _token():
    # Changing FMV_PASSWORD signs everyone out.
    return hmac.new(_session_secret(), config.FMV_PASSWORD.encode(), hashlib.sha256).hexdigest()


def _proxied(req: Request):
    return any(h in req.headers for h in FORWARD_HEADERS)


def _trusted(req: Request):
    """A direct connection from a TRUSTED_NETWORKS address."""
    if not _nets or _proxied(req) or not req.client:
        return False
    try:
        ip = ipaddress.ip_address(req.client.host)
    except ValueError:
        return False
    return any(ip in n for n in _nets)


def _is_remote(req: Request):
    """Limited visitor: a password is set and the request is not from a trusted network."""
    return bool(config.FMV_PASSWORD) and not _trusted(req)


def _client_ip(req: Request):
    return (req.headers.get("cf-connecting-ip") or req.headers.get("x-real-ip")
            or (req.headers.get("x-forwarded-for") or "").split(",")[0].strip()
            or (req.client.host if req.client else "?"))


def _signed_in(req: Request):
    return hmac.compare_digest(req.cookies.get("fmv_auth", ""), _token())


OPEN_PATHS = ("/login", "/logout", "/api/health", "/static/app.css", "/static/fonts/", "/static/img/")


@app.middleware("http")
async def guard(req: Request, call_next):
    path = req.url.path
    if config.FMV_PASSWORD and not path.startswith(OPEN_PATHS) and not _trusted(req) and not _signed_in(req):
        if path.startswith("/api/"):
            return JSONResponse({"error": "Sign in required"}, status_code=401)
        return RedirectResponse("/login")
    # API writes must carry a custom header. Browsers cannot add one cross-site without CORS approval,
    # which this app never gives, so other websites cannot trigger actions through a visitor's browser.
    if req.method == "POST" and path.startswith("/api/") and req.headers.get("x-fmv") != "1":
        return JSONResponse({"error": "Missing request header"}, status_code=403)
    resp = await call_next(req)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return resp


LOGIN_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign in · Field Manual Vault</title><link rel="stylesheet" href="/static/app.css"></head>
<body class="login"><form method="post" action="/login" class="login-card"><h1>Field Manual Vault</h1>
<p>This library is private. Enter the password you were given.</p>{err}
<label>Password <input type="password" name="password" autofocus autocomplete="current-password"></label>
<button type="submit">Sign in</button></form></body></html>"""

_failures = collections.defaultdict(collections.deque)


@app.get("/login", response_class=HTMLResponse)
def login_page():
    return LOGIN_HTML.format(err="")


@app.post("/login")
async def login(req: Request):
    ip, now = _client_ip(req), time.time()
    dq = _failures[ip]
    while dq and now - dq[0] > 900:
        dq.popleft()
    if len(dq) >= config.LOGIN_ATTEMPTS:
        return HTMLResponse(LOGIN_HTML.format(err='<p class="error">Too many attempts. Wait 15 minutes and try again.</p>'),
                            status_code=429)
    form = await req.form()
    if config.FMV_PASSWORD and hmac.compare_digest(str(form.get("password", "")).encode(), config.FMV_PASSWORD.encode()):
        dq.clear()
        r = RedirectResponse("/", status_code=303)
        https = req.url.scheme == "https" or req.headers.get("x-forwarded-proto") == "https" or "cf-connecting-ip" in req.headers
        r.set_cookie("fmv_auth", _token(), max_age=60 * 60 * 24 * config.SESSION_DAYS, httponly=True,
                     samesite="lax", secure=https)
        return r
    dq.append(now)
    await asyncio.sleep(1)                      # slows password guessing
    return HTMLResponse(LOGIN_HTML.format(err='<p class="error">That password did not match.</p>'), status_code=401)


@app.get("/logout")
def logout():
    r = RedirectResponse("/login" if config.FMV_PASSWORD else "/", status_code=303)
    r.delete_cookie("fmv_auth")
    return r


# ---------------------------------------------------------------- pages + static

@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/")
def home():
    return FileResponse(config.STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


# ---------------------------------------------------------------- catalog API

def _filters(req: Request):
    return {k: req.query_params.get(k) for k in ("family", "grp", "status", "branch", "collection", "yfrom", "yto")
            if req.query_params.get(k)}


@app.get("/api/stats")
def stats():
    con = db.get()
    tot = dict(con.execute("SELECT COUNT(*) n, SUM(status='active') active, MIN(year) y0, MAX(year) y1, "
                           "SUM(pages) pages FROM pubs").fetchone())
    fam = collections.OrderedDict()
    for r in con.execute("SELECT family, grp, COUNT(*) n, SUM(status='active') active FROM pubs "
                         "GROUP BY family, grp ORDER BY family, n DESC"):
        f = fam.setdefault(r["family"], {"family": r["family"], "n": 0, "groups": []})
        f["n"] += r["n"]
        f["groups"].append({"grp": r["grp"], "n": r["n"], "active": r["active"]})
    years = [dict(r) for r in con.execute(
        "SELECT year, SUM(status='active') active, SUM(status!='active') superseded FROM pubs "
        "WHERE year IS NOT NULL GROUP BY year ORDER BY year")]
    cited = [dict(r) for r in con.execute(
        "SELECT id, designation, title, cited_by, status FROM pubs WHERE status='active' "
        "ORDER BY cited_by DESC LIMIT 12")]
    return {"totals": tot, "families": sorted(fam.values(), key=lambda f: -f["n"]), "years": years,
            "most_cited": cited, "vault_dir": str(config.VAULT_DIR)}


@app.get("/api/browse")
def browse(req: Request, sort: str = "designation", offset: int = 0, limit: int = 60, q: str = ""):
    con = db.get()
    f = _filters(req)
    where, args = "WHERE 1=1", []
    for k, col in search.FILTER_COLS.items():
        if f.get(k):
            where += f" AND {col} = ?"
            args.append(f[k])
    if f.get("yfrom"):
        where += " AND p.year >= ?"
        args.append(int(f["yfrom"]))
    if f.get("yto"):
        where += " AND p.year <= ?"
        args.append(int(f["yto"]))
    if q.strip():
        where += " AND (p.designation LIKE ? OR p.title LIKE ?)"
        args += [f"%{q.strip()}%"] * 2
    order = {"designation": "p.designation COLLATE NOCASE, p.year DESC",
             "newest": "p.year DESC, p.designation", "oldest": "p.year IS NULL, p.year, p.designation",
             "cited": "p.cited_by DESC, p.designation"}.get(sort, "p.designation")
    total = con.execute(f"SELECT COUNT(*) FROM pubs p {where}", args).fetchone()[0]
    rows = [dict(r) for r in con.execute(
        f"SELECT p.id, p.designation, p.title, p.edition_date, p.year, p.status, p.family, p.grp, p.branch, "
        f"p.pages, p.cited_by FROM pubs p {where} ORDER BY {order} LIMIT ? OFFSET ?",
        (*args, min(limit, 200), offset))]
    return {"total": total, "results": rows}


@app.get("/api/pub/{pid}")
def pub(pid: str):
    con = db.get()
    r = con.execute("SELECT * FROM pubs WHERE id=?", (pid,)).fetchone()
    if not r:
        raise HTTPException(404, "No publication with that id")
    p = dict(r)
    p["formats"] = {k: vaultfs.zip_exists(p[f"{k}_path"]) for k in ("pdf", "epub", "md")}
    p["editions"] = [dict(x) for x in con.execute(
        "SELECT id, designation, title, edition_date, status FROM pubs WHERE designation=? "
        "ORDER BY edition_date DESC", (p["designation"],))]
    p["cites"] = [dict(x) for x in con.execute(
        "SELECT e.cited, e.target, e.mentions, t.title AS target_title, t.status AS target_status, "
        "d.title AS des_title FROM edges e LEFT JOIN pubs t ON t.id = e.target "
        "LEFT JOIN designations d ON d.designation = e.cited WHERE e.src=? ORDER BY e.mentions DESC", (pid,))]
    p["cited_by_list"] = [dict(x) for x in con.execute(
        "SELECT s.id, s.designation, s.title, s.edition_date, s.status, e.mentions FROM edges e "
        "JOIN pubs s ON s.id = e.src WHERE e.target=? ORDER BY s.status='active' DESC, e.mentions DESC "
        "LIMIT 200", (pid,))]
    p["outline"] = [dict(x) for x in con.execute(
        "SELECT section, MIN(page) page FROM pages WHERE pub_id=? AND section != '' GROUP BY section "
        "ORDER BY page LIMIT 400", (pid,))]
    for k in ("pdf_path", "epub_path", "md_path", "sha_pdf", "sha_epub", "sha_md", "text_sha", "vec_sha"):
        p.pop(k, None)
    return p


@app.get("/api/search")
def do_search(req: Request, q: str, mode: str = "hybrid", limit: int = 30):
    if not q.strip():
        return {"results": [], "facets": {}, "stats": {}}
    return search.grouped(q.strip()[:300], _filters(req), mode=mode, limit=min(limit, 100))


# ---------------------------------------------------------------- files

_EXT = {"pdf": "application/pdf", "epub": "application/epub+zip", "md": "text/markdown; charset=utf-8"}


def _nice_name(p, ext):
    base = re.sub(r"[^\w .,()\-]+", "", f"{p['designation']} ({(p['edition_date'] or '')[:7]}) {p['title']}")
    return re.sub(r"\s+", " ", base).strip()[:150] + "." + ext


@app.get("/api/file/{pid}.{ext}")
def file(pid: str, ext: str, req: Request, dl: int = 0):
    if ext not in _EXT:
        raise HTTPException(404)
    r = db.get().execute("SELECT * FROM pubs WHERE id=?", (pid,)).fetchone()
    if not r:
        raise HTTPException(404, "No publication with that id")
    try:
        e = vaultfs.entry(r[f"{ext}_path"])
    except (FileNotFoundError, KeyError):
        raise HTTPException(404, f"The {ext.upper()} zip for this publication is not in the vault folder")
    name = _nice_name(r, ext)
    disp = f"{'attachment' if dl else 'inline'}; filename*=UTF-8''{quote(name)}"
    headers = {"Accept-Ranges": "bytes", "Content-Disposition": disp, "Cache-Control": "private, max-age=86400"}
    if not e.stored:
        data = vaultfs.read_all(r[f"{ext}_path"])
        return Response(data, media_type=_EXT[ext], headers=headers)
    size = e.size
    rng = req.headers.get("range")
    m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
    if m and (m.group(1) or m.group(2)):
        if m.group(1):
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else size - 1
        else:
            start, end = max(0, size - int(m.group(2))), size - 1
        end = min(end, size - 1)
        if start > end:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        headers.update({"Content-Range": f"bytes {start}-{end}/{size}", "Content-Length": str(end - start + 1)})
        return StreamingResponse(vaultfs.iter_range(e, start, end), status_code=206, media_type=_EXT[ext],
                                 headers=headers)
    headers["Content-Length"] = str(size)
    return StreamingResponse(vaultfs.iter_range(e, 0, size - 1), media_type=_EXT[ext], headers=headers)


_doc_lock = threading.Lock()
_docs = collections.OrderedDict()


def _render(pid, page, width):
    """Draw one PDF page as a JPEG. PDFium is not thread-safe, so renders take turns."""
    import io
    r = db.get().execute("SELECT pdf_path FROM pubs WHERE id=?", (pid,)).fetchone()
    if not r:
        raise HTTPException(404)
    with _doc_lock:
        doc = _docs.get(pid)
        if doc is None:
            doc = vaultfs.open_pdf(r["pdf_path"])
            _docs[pid] = doc
            while len(_docs) > 4:
                _docs.popitem(last=False)[1].close()
        _docs.move_to_end(pid)
        if page < 1 or page > len(doc):
            raise HTTPException(404)
        pg = doc[page - 1]
        img = pg.render(scale=width / max(pg.get_width(), 1)).to_pil().convert("RGB")
        pg.close()
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=72, optimize=True)
    return buf.getvalue()


@app.get("/api/thumb/{pid}/{name}.jpg")
async def thumb(pid: str, name: str):
    if not re.fullmatch(r"[\w.\-]+", pid) or not re.fullmatch(r"cover|\d+", name):
        raise HTTPException(404)
    d = config.THUMB_DIR / pid
    path = d / f"{name}.jpg"
    hdr = {"Cache-Control": "public, max-age=604800"}
    if path.exists():
        return FileResponse(path, headers=hdr)
    page = 1 if name == "cover" else int(name)
    width = 240 if name == "cover" else 200
    data = await asyncio.to_thread(_render, pid, page, width)
    d.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return Response(data, media_type="image/jpeg", headers=hdr)


# ---------------------------------------------------------------- ask the vault

_ask_log = collections.defaultdict(collections.deque)

SYSTEM = """You answer questions using only the numbered passages from U.S. military publications provided.
Rules:
- Every factual sentence ends with the passage number(s) it came from, like [2] or [1][4].
- If the passages do not answer the question, say so plainly in one sentence and suggest a better search.
- Prefer current (active) publications over superseded ones when they disagree, and say which is which.
- Be concise: a short paragraph or a few bullet points. No preamble, no closing summary.
- Some passages are OCR text from scanned originals and may contain garbled characters; ignore noise."""


@app.post("/api/ask")
async def ask(req: Request):
    body = await req.json()
    q = (body.get("q") or "").strip()[:500]
    if not q:
        raise HTTPException(400, "Type a question first")
    model = body.get("model") or config.ASK_MODEL
    if model not in config.ASK_MODELS:
        model = config.ASK_MODEL
    if _is_remote(req):
        if not config.REMOTE_ASK:
            raise HTTPException(403, "Answers are only available on the home network")
        dq, now = _ask_log[_client_ip(req)], time.time()
        while dq and now - dq[0] > 60:
            dq.popleft()
        if len(dq) >= config.ASK_PER_MINUTE:
            raise HTTPException(429, "Too many questions in a minute; wait a moment and ask again")
        dq.append(now)
    f = {k: v for k, v in (body.get("filters") or {}).items() if v}
    sources = await asyncio.to_thread(search.passages, q, f, config.ASK_CONTEXT_PASSAGES)

    async def gen():
        yield json.dumps({"type": "sources", "sources": [{k: s[k] for k in s if k != "text"} for s in sources],
                          "model": model}) + "\n"
        if not sources:
            yield json.dumps({"type": "token", "t": "Nothing in the indexed publications matches that question. "
                              "Try different words, or index more of the vault."}) + "\n"
            yield json.dumps({"type": "done"}) + "\n"
            return
        ctx = "\n\n".join(
            f"[{i + 1}] {s['designation']} ({s['date'] or 'undated'}, {s['status']}) \"{s['title']}\", "
            f"page {s['page']}{' — ' + s['section'] if s['section'] else ''}:\n{s['text']}"
            for i, s in enumerate(sources))
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": f"Passages:\n\n{ctx}\n\nQuestion: {q}"}]
        try:
            async for piece in ollama.chat_stream(model, messages):
                yield json.dumps({"type": "token", "t": piece}) + "\n"
        except Exception as e:  # noqa: BLE001
            yield json.dumps({"type": "error", "error": f"No answer from {model}: {e}"}) + "\n"
        yield json.dumps({"type": "done"}) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- indexing control

@app.get("/api/index")
def index_status():
    con = db.get()
    st = dict(indexer.runner.status)
    if st.get("started") and st.get("done"):
        el = time.time() - st["started"]
        st["rate"] = st["done"] / el
        st["eta_s"] = int((st["total"] - st["done"]) / st["rate"]) if st["rate"] else None
    return {"runner": st, "families": indexer.coverage(), "ollama": ollama.available(),
            "models": {"embed": config.EMBED_MODEL, "ask": config.ASK_MODELS},
            "counts": {**dict(con.execute("SELECT (SELECT COUNT(*) FROM pages) pages, "
                                          "(SELECT COUNT(*) FROM chunks) chunks").fetchone()),
                       "vectors": db.vec_count()},
            "embeddings": embeddings.state(),
            "held_removals": catalog.held_removals(),
            "db_bytes": config.DB_PATH.stat().st_size if config.DB_PATH.exists() else 0,
            "remote": False}


def _rebuild_vectors():
    db.drop_vec()
    embeddings.forget()
    log.warning("meaning vectors deleted for a rebuild with %s", config.EMBED_MODEL)


def _local_only(req: Request):
    # With trusted networks configured, only they may control indexing; signed-in visitors may not.
    if config.FMV_PASSWORD and _nets and not _trusted(req):
        raise HTTPException(403, "Indexing can only be controlled from a trusted network")


@app.post("/api/index/{action}")
async def index_action(action: str, req: Request):
    _local_only(req)
    body = {}
    if req.headers.get("content-type", "").startswith("application/json"):
        body = await req.json()
    r = indexer.runner
    if action == "start":
        steps = body.get("steps") or ["text", "vectors"]
        r.submit(body.get("scope") or "all", [s for s in steps if s in ("text", "vectors")])
    elif action == "pause":
        r.pause()
    elif action == "resume":
        r.resume()
    elif action == "cancel":
        r.cancel()
    elif action in ("rebuild-vectors", "accept-model", "remove-missing"):
        want = {"rebuild-vectors": "rebuild", "accept-model": "accept", "remove-missing": "remove"}[action]
        if body.get("confirm") != want:
            raise HTTPException(400, f'Send {{"confirm": "{want}"}} to confirm')
        if r.status["state"] in ("running", "paused"):
            raise HTTPException(409, "Stop indexing first")
        if action == "rebuild-vectors":
            await asyncio.to_thread(_rebuild_vectors)
        elif action == "accept-model":
            cur = (await asyncio.to_thread(embeddings.state, 0))["current"]
            if not cur:
                raise HTTPException(503, "Ollama is not reachable")
            embeddings.record(cur)
        else:
            await asyncio.to_thread(catalog.load, True, True)
        return {"ok": True}
    elif action == "rescan":
        changed = await asyncio.to_thread(catalog.load, True)
        con = db.get()
        con.execute("UPDATE pubs SET text_error=NULL WHERE text_error IS NOT NULL")   # retry unreadable files
        con.commit()
        return {"ok": True, "catalog_reloaded": changed}
    else:
        raise HTTPException(404)
    return {"ok": True}


@app.get("/api/config")
def client_config(req: Request):
    can_index = not (config.FMV_PASSWORD and _nets and not _trusted(req))
    return {"ask_models": config.ASK_MODELS, "ask_default": config.ASK_MODEL,
            "remote": _is_remote(req), "remote_ask": config.REMOTE_ASK, "can_index": can_index,
            "signed_in": bool(config.FMV_PASSWORD) and _signed_in(req), "vectors": search.has_vectors()}
