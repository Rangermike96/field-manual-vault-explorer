"""Build a small test vault from a real one, for developing without touching the full 108 GB.

Copies index.csv and the citation map, then writes new zips holding only a few publications
per family, with the same paths and compression as the real vault (PDF and EPUB stored, MD deflated).

    python tools/make_test_vault.py "/path/to/T.Rex Arms Field Manual Vault" ./testvault --per-family 3
"""
import argparse
import csv
import shutil
import zipfile
from collections import defaultdict
from pathlib import Path

csv.field_size_limit(10**9)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("vault", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--per-family", type=int, default=3)
    ap.add_argument("--max-pdf-mb", type=float, default=15)
    a = ap.parse_args()

    a.out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(a.vault / "index.csv", a.out / "index.csv")
    if (a.vault / "citation-map").exists():
        shutil.copytree(a.vault / "citation-map", a.out / "citation-map", dirs_exist_ok=True)

    rows = list(csv.DictReader(open(a.vault / "index.csv", encoding="utf-8", newline="")))
    taken, zips = defaultdict(int), {}

    def zf(rel):
        if rel not in zips:
            zips[rel] = zipfile.ZipFile(a.vault / rel)
        return zips[rel]

    for r in rows:
        if taken[r["family"]] >= a.per_family:
            continue
        z, _, inner = r["pdf_path"].partition(".zip/")
        try:
            if zf(z + ".zip").getinfo(inner).file_size > a.max_pdf_mb * 1e6:
                continue
        except (FileNotFoundError, KeyError):
            continue
        for col, method in (("pdf_path", zipfile.ZIP_STORED), ("epub_path", zipfile.ZIP_STORED),
                            ("md_path", zipfile.ZIP_DEFLATED)):
            z, _, inner = r[col].partition(".zip/")
            dest = a.out / (z + ".zip")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(dest, "a", method) as out:
                if inner not in out.namelist():
                    out.writestr(zipfile.ZipInfo(inner), zf(z + ".zip").read(inner), compress_type=method)
        taken[r["family"]] += 1
        print(f"{r['family']}: {r['designation']}")
    print(f"test vault written to {a.out}")


if __name__ == "__main__":
    main()
