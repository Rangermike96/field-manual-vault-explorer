"""Hybrid search: FTS5 keyword ranking + sqlite-vec meaning ranking, fused with Reciprocal Rank Fusion."""
import logging
import re
import time

from . import db, embeddings

log = logging.getLogger("fmv.search")

STOP = set("""a an and are as at be by for from how i in is it of on or that the this to was what when where
which who why with without do does did can should would could my me we our you your about into over under
than then there their they them these those if not no yes""".split())

RRF_K = 60
FILTER_COLS = {"family": "p.family", "grp": "p.grp", "status": "p.status", "branch": "p.branch",
               "collection": "p.collection"}


def _terms(q):
    """Quoted phrases stay phrases; 'FM 3-21.8' style tokens become phrases of their parts."""
    out = []
    for tok in re.findall(r'"[^"]+"|[\w][\w.\-/]*', q):
        if tok.startswith('"'):
            words = re.findall(r"\w+", tok)
            if words:
                out.append(("phrase", words))
        else:
            words = re.findall(r"\w+", tok)
            if words:
                out.append(("word" if len(words) == 1 else "phrase", words))
    return out


def _fts(terms, op, drop_stop):
    parts = []
    for kind, words in terms:
        if kind == "word" and drop_stop and words[0].lower() in STOP:
            continue
        w = " ".join(words).replace('"', "")
        parts.append(f'"{w}"' if kind == "phrase" else f'"{w}"*' if len(w) > 3 and op == "OR" else f'"{w}"')
    return f" {op} ".join(parts)


def _filters(f):
    sql, args = [], []
    for k, col in FILTER_COLS.items():
        v = f.get(k)
        if v:
            sql.append(f"{col} = ?")
            args.append(v)
    if f.get("yfrom"):
        sql.append("p.year >= ?")
        args.append(int(f["yfrom"]))
    if f.get("yto"):
        sql.append("p.year <= ?")
        args.append(int(f["yto"]))
    return ("".join(f" AND {s}" for s in sql), args)


def keyword_pages(q, f, limit=200):
    con = db.get()
    terms = _terms(q)
    if not terms:
        return []
    fsql, fargs = _filters(f)
    base = (f"SELECT pg.rowid AS rid, pg.pub_id, pg.page, pg.section, bm25(pages_fts, 1.0, 0.4) AS score, "
            f"snippet(pages_fts, 0, char(2), char(3), ' … ', 30) AS snip "
            f"FROM pages_fts JOIN pages pg ON pg.rowid = pages_fts.rowid JOIN pubs p ON p.id = pg.pub_id "
            f"WHERE pages_fts MATCH ?{fsql} ORDER BY score LIMIT ?")
    seen, out = set(), []
    queries = [_fts(terms, "AND", drop_stop=True)]
    if len([t for t in terms if not (t[0] == "word" and t[1][0].lower() in STOP)]) > 1:
        queries.append(_fts(terms, "OR", drop_stop=True))
    for mq in queries:
        if not mq or len(out) >= limit // 2:
            break
        try:
            rows = con.execute(base, (mq, *fargs, limit)).fetchall()
        except Exception as e:  # noqa: BLE001  (malformed MATCH)
            log.info("fts query %r failed: %s", mq, e)
            continue
        for r in rows:
            if r["rid"] not in seen:
                seen.add(r["rid"])
                out.append(dict(r))
    return out


def has_vectors():
    """Meaning search runs only when vectors exist and were built by the configured model."""
    try:
        return embeddings.state()["state"] == "ok"
    except Exception:  # noqa: BLE001
        return False


def vector_pages(q, f, k=120):
    con = db.get()
    try:
        qv = embeddings.embed_query(q)
    except Exception as e:  # noqa: BLE001
        log.warning("query embedding failed: %s", e)
        return []
    if not qv.any():
        return []
    where, args = "", []
    for col in ("status", "family"):           # metadata columns stored in vec0
        if f.get(col):
            where += f" AND {col} = ?"
            args.append(f[col])
    rows = con.execute(
        f"SELECT rowid, distance FROM vec_chunks WHERE embedding MATCH vec_int8(?) AND k = ?{where}",
        (qv.tobytes(), k, *args)).fetchall()
    if not rows:
        return []
    dist = {r[0]: r[1] for r in rows if r[1] is not None}
    if not dist:
        return []
    ph = ",".join("?" * len(dist))
    fsql, fargs = _filters({k2: v for k2, v in f.items() if k2 not in ("status", "family")})
    hits = con.execute(
        f"SELECT c.rowid AS cid, pg.rowid AS rid, pg.pub_id, pg.page, pg.section, "
        f"substr(pg.text, c.start + 1, c.stop - c.start) AS chunk "
        f"FROM chunks c JOIN pages pg ON pg.rowid = c.page_rowid JOIN pubs p ON p.id = pg.pub_id "
        f"WHERE c.rowid IN ({ph}){fsql}", (*dist.keys(), *fargs)).fetchall()
    best = {}
    for h in sorted(hits, key=lambda h: dist[h["cid"]]):
        if h["rid"] not in best:
            d = dict(h)
            d["distance"] = dist[h["cid"]]
            best[h["rid"]] = d
    return list(best.values())


def catalog_matches(q, f, limit=8):
    """Publications whose designation or title match: these lead the results."""
    con = db.get()
    terms = _terms(q)
    if not terms:
        return []
    mq = _fts(terms, "AND", drop_stop=False)
    fsql, fargs = _filters(f)
    try:
        rows = con.execute(
            f"SELECT p.id, bm25(pubs_fts, 4.0, 1.0) AS score FROM pubs_fts JOIN pubs p ON p.id = pubs_fts.id "
            f"WHERE pubs_fts MATCH ?{fsql} ORDER BY score LIMIT ?", (mq, *fargs, limit)).fetchall()
    except Exception:  # noqa: BLE001
        return []
    norm = re.sub(r"\W+", "", q).lower()
    out = []
    for r in rows:
        d = con.execute("SELECT designation FROM pubs WHERE id=?", (r["id"],)).fetchone()[0]
        out.append({"id": r["id"], "exact": re.sub(r"\W+", "", d).lower() == norm})
    return out


def hybrid(q, f, mode="hybrid", want_text=False):
    t0 = time.time()
    kw = keyword_pages(q, f) if mode in ("hybrid", "keyword") else []
    vec = vector_pages(q, f) if mode in ("hybrid", "meaning") and has_vectors() else []
    pages = {}
    for rank, h in enumerate(kw):
        e = pages.setdefault(h["rid"], {**h, "via": [], "rrf": 0.0})
        e["rrf"] += 1.0 / (RRF_K + rank)
        e["via"].append("keyword")
    for rank, h in enumerate(vec):
        e = pages.setdefault(h["rid"], {**h, "via": [], "rrf": 0.0, "snip": None})
        e["rrf"] += 1.0 / (RRF_K + rank)
        e["via"].append("meaning")
        e.setdefault("chunk", h.get("chunk"))
        if not e.get("chunk"):
            e["chunk"] = h.get("chunk")
    ranked = sorted(pages.values(), key=lambda e: -e["rrf"])
    return ranked, {"keyword": len(kw), "meaning": len(vec), "ms": int((time.time() - t0) * 1000)}


def _excerpt(text, q, width=320):
    words = [w for k, ws in _terms(q) for w in ws if w.lower() not in STOP]
    pos = -1
    low = text.lower()
    for w in words:
        pos = low.find(w.lower())
        if pos >= 0:
            break
    start = max(0, pos - width // 3) if pos >= 0 else 0
    s = " ".join(text[start:start + width].split())
    return ("… " if start else "") + s + (" …" if start + width < len(text) else "")


def grouped(q, f, mode="hybrid", limit=30):
    con = db.get()
    ranked, stats = hybrid(q, f, mode)
    pubs = {}
    for e in ranked:
        g = pubs.setdefault(e["pub_id"], {"id": e["pub_id"], "pages": [], "score": 0.0})
        g["pages"].append(e)
    lead = catalog_matches(q, f)
    for i, m in enumerate(lead):
        g = pubs.setdefault(m["id"], {"id": m["id"], "pages": [], "score": 0.0})
        g["title_hit"] = True
        g["exact"] = m["exact"]
    for g in pubs.values():
        s = [p["rrf"] for p in g["pages"]]
        g["score"] = (s[0] if s else 0) + 0.35 * sum(s[1:4])
        if g.get("title_hit"):
            g["score"] += 0.02
        if g.get("exact"):
            g["score"] += 1.0
    order = sorted(pubs.values(), key=lambda g: -g["score"])
    facets = {"family": {}, "status": {}}
    meta = {}
    ids = [g["id"] for g in order]
    for i in range(0, len(ids), 900):
        part = ids[i:i + 900]
        for r in con.execute(f"SELECT id, designation, title, edition_date, year, status, family, grp, branch, "
                             f"collection, pages, cited_by FROM pubs WHERE id IN ({','.join('?' * len(part))})", part):
            meta[r["id"]] = dict(r)
    for g in order:
        m = meta.get(g["id"], {})
        for k in facets:
            v = m.get(k)
            if v:
                facets[k][v] = facets[k].get(v, 0) + 1
    out = []
    for g in order[:limit]:
        m = meta.get(g["id"])
        if not m:
            continue
        pages = []
        for p in g["pages"][:4]:
            snip = p.get("snip")
            if not snip:
                snip = _excerpt(p.get("chunk") or "", q)
            pages.append({"page": p["page"], "section": p.get("section") or "", "snip": snip,
                          "via": p["via"]})
        out.append({**m, "matches": pages, "hits": len(g["pages"]), "exact": bool(g.get("exact"))})
    stats["pubs"] = len(order)
    return {"results": out, "facets": facets, "stats": stats}


def passages(q, f, n):
    """Top pages turned into short passages for the answer model."""
    con = db.get()
    ranked, _ = hybrid(q, f)
    out, per_pub = [], {}
    for e in ranked:
        if len(out) >= n:
            break
        if per_pub.get(e["pub_id"], 0) >= 3:
            continue
        row = con.execute("SELECT pg.text, p.designation, p.title, p.edition_date, p.status FROM pages pg "
                          "JOIN pubs p ON p.id = pg.pub_id WHERE pg.rowid=?", (e["rid"],)).fetchone()
        if not row:
            continue
        text = e.get("chunk") if "meaning" in e["via"] and "keyword" not in e["via"] else None
        if not text:
            text = _excerpt(row["text"], q, width=1400)
        per_pub[e["pub_id"]] = per_pub.get(e["pub_id"], 0) + 1
        out.append({"pub_id": e["pub_id"], "page": e["page"], "section": e.get("section") or "",
                    "designation": row["designation"], "title": row["title"], "date": row["edition_date"],
                    "status": row["status"], "text": " ".join(text.split())[:1600]})
    return out
