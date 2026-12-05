"""Load index.csv and the citation map into the database."""
import csv
import html
import logging
import re

from . import config, db

log = logging.getLogger("fmv.catalog")
csv.field_size_limit(10**9)


def _find(name):
    for p in (config.VAULT_DIR / name, config.VAULT_DIR / "citation-map" / name):
        if p.exists():
            return p
    return None


def _year(d):
    m = re.match(r"(\d{4})", d or "")
    return int(m.group(1)) if m else None


def held_removals():
    import json
    try:
        return json.loads(db.meta_get("held_removals", "[]"))
    except ValueError:
        return []


def load(force=False, allow_mass_removal=False):
    idx = _find("index.csv")
    if idx is None:
        log.error("index.csv not found in %s", config.VAULT_DIR)
        return False
    stamp = f"{idx.stat().st_mtime_ns}:{idx.stat().st_size}"
    if not force and db.meta_get("index_stamp") == stamp:
        return False
    con = db.get()
    rows = list(csv.DictReader(open(idx, encoding="utf-8", newline="")))
    seen = set()
    for r in rows:
        seen.add(r["id"])
        con.execute(
            """INSERT INTO pubs(id,designation,title,edition_date,year,status,collection,branch,pub_type,
                 family,grp,pdf_path,epub_path,md_path,sha_pdf,sha_epub,sha_md)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET designation=excluded.designation,title=excluded.title,
                 edition_date=excluded.edition_date,year=excluded.year,status=excluded.status,
                 collection=excluded.collection,branch=excluded.branch,pub_type=excluded.pub_type,
                 family=excluded.family,grp=excluded.grp,pdf_path=excluded.pdf_path,
                 epub_path=excluded.epub_path,md_path=excluded.md_path,sha_pdf=excluded.sha_pdf,
                 sha_epub=excluded.sha_epub,sha_md=excluded.sha_md""",
            (r["id"], html.unescape(r["designation"]), html.unescape(r["title"]), r["edition_date"],
             _year(r["edition_date"]), r["status"], r["collection"], r["branch"], r["pub_type"],
             r["family"], r["group"], r["pdf_path"], r["epub_path"], r["md_path"],
             r.get("sha256_pdf"), r.get("sha256_epub"), r.get("sha256_md")))
    # Publications dropped from a new release: remove them and their index rows. A large drop is more
    # likely a wrong or damaged index.csv than a real release, so it waits for confirmation instead.
    existing = [x[0] for x in con.execute("SELECT id FROM pubs")]
    gone = [pid for pid in existing if pid not in seen]
    limit = max(25, len(existing) // 20)
    if len(gone) > limit and not allow_mass_removal:
        import json
        log.warning("index.csv no longer lists %d publications; keeping them until removal is confirmed", len(gone))
        db.meta_set("held_removals", json.dumps(gone))
        gone = []
    else:
        db.meta_set("held_removals", "[]")
    for pid in gone:
        remove_pub_index(con, pid)
        con.execute("DELETE FROM pubs WHERE id=?", (pid,))
    con.execute("DELETE FROM pubs_fts")
    con.execute("INSERT INTO pubs_fts(id,designation,title) SELECT id,designation,title FROM pubs")
    _load_citations(con)
    con.commit()
    db.meta_set("index_stamp", stamp)
    log.info("catalog loaded: %d publications (%d removed)", len(rows), len(gone))
    return True


def _load_citations(con):
    nodes, edges = _find("nodes.csv"), _find("edges.csv")
    if not nodes or not edges:
        log.warning("citation map not found; editions and citations will be limited")
        return
    con.execute("DELETE FROM designations")
    cited = {}
    for r in csv.DictReader(open(nodes, encoding="utf-8", newline="")):
        n = int(r.get("cited_by_count") or 0)
        if r["kind"] == "publication":
            cited[r["node"]] = n
        else:
            con.execute("INSERT OR REPLACE INTO designations VALUES(?,?,?,?)",
                        (r["designation"], r.get("title") or "", 1 if r.get("held") == "true" else 0, n))
    con.executemany("UPDATE pubs SET cited_by=? WHERE id=?", [(n, k) for k, n in cited.items()])
    con.execute("DELETE FROM edges")
    con.executemany("INSERT INTO edges VALUES(?,?,?,?)",
                    ((r["source_id"], r["cited_designation"], r["target_id"] or None, int(r["mentions"] or 1))
                     for r in csv.DictReader(open(edges, encoding="utf-8", newline=""))))


def remove_pub_index(con, pid):
    """Drop a publication's page text, keyword index rows and vectors."""
    ids = [r[0] for r in con.execute("SELECT rowid FROM chunks WHERE pub_id=?", (pid,))]
    if db.vec_dim() is None:
        ids = []
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        con.execute(f"DELETE FROM vec_chunks WHERE rowid IN ({','.join('?' * len(part))})", part)
    con.execute("DELETE FROM chunks WHERE pub_id=?", (pid,))
    for row in con.execute("SELECT rowid, text, section FROM pages WHERE pub_id=?", (pid,)).fetchall():
        con.execute("INSERT INTO pages_fts(pages_fts, rowid, text, section) VALUES('delete',?,?,?)",
                    (row[0], row[1], row[2]))
    con.execute("DELETE FROM pages WHERE pub_id=?", (pid,))
    con.execute("UPDATE pubs SET text_sha=NULL, vec_sha=NULL, pages=NULL WHERE id=?", (pid,))
