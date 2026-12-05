#!/bin/bash
# Field Manual Vault survey: reports the vault layout, zip compression, index.csv consistency and
# Markdown statistics, and saves a few sample publications. Needs Docker (uses python:3.12-slim).
# Read-only on the vault. Writes a report + a few sample files to $OUT.
# Usage:  bash tools/fmv_survey.sh "/path/to/T.Rex Arms Field Manual Vault" [output dir]
VAULT="${1:?pass the vault folder path}"
OUT="${2:-$PWD/fmv-survey}"
mkdir -p "$OUT"
REPORT="$OUT/survey.txt"

{
echo "########## HOST"
date; uname -r; echo "cpus: $(nproc)"; free -h | head -2
nvidia-smi --query-gpu=index,name,memory.total,memory.used --format=csv 2>/dev/null || echo "no nvidia-smi"
echo; echo "## disk"; df -h "$VAULT" /mnt/user/appdata /mnt/cache 2>/dev/null
echo; echo "## containers"; docker ps --format '{{.Names}}\t{{.Image}}\t{{.Ports}}'
OLL=$(docker ps --format '{{.Names}} {{.Image}}' | grep -i ollama | head -1 | cut -d' ' -f1)
[ -n "$OLL" ] && { echo; echo "## ollama models ($OLL)"; docker exec "$OLL" ollama list; }
echo; echo "## kiwix/zim present?"; find "$VAULT/.." -maxdepth 3 -iname '*.zim' -printf '%s %p\n' 2>/dev/null
} > "$REPORT" 2>&1

docker run --rm -i -v "$VAULT":/vault:ro -v "$OUT":/out python:3.12-slim python -I - >> "$REPORT" 2>&1 <<'PY'
import os, csv, zipfile, io, re, html, statistics as st, collections as C
csv.field_size_limit(10**9)
ROOT=None
for d,ds,fs in os.walk('/vault'):
    if 'index.csv' in fs: ROOT=d; break
    if d.count('/')>5: ds[:]=[]
ROOT=ROOT or '/vault'
print("\n########## VAULT ROOT:", ROOT.replace('/vault','<VAULT>'))
gb=lambda n:f"{n/1e9:.2f}GB"
print("\n## top-level"); [print(f"  {e.name}{'/' if e.is_dir() else ''}  {'' if e.is_dir() else gb(e.stat().st_size)}") for e in sorted(os.scandir(ROOT),key=lambda e:e.name)]

loose=C.Counter(); zips={}
for d,ds,fs in os.walk(ROOT):
    for f in fs:
        p=os.path.join(d,f); ext=f.rsplit('.',1)[-1].lower()
        if ext=='zip': zips[os.path.relpath(p,ROOT)]=p
        elif ext in('pdf','epub','md'): loose[ext]+=1
print("\n## loose (already-extracted) pdf/epub/md files outside zips:", dict(loose) or "none")

print(f"\n## zips ({len(zips)}): size | entries | uncompressed | compression | ext mix")
names={}; meth=C.Counter()
for rel in sorted(zips):
    try: z=zipfile.ZipFile(zips[rel])
    except Exception as e: print("  BAD",rel,e); continue
    il=z.infolist(); names[rel]={i.filename for i in il}
    cm=C.Counter({0:'stored',8:'deflate',12:'bz2',14:'lzma',93:'zstd'}.get(i.compress_type,i.compress_type) for i in il); meth.update(cm)
    ex=C.Counter(i.filename.rsplit('.',1)[-1].lower() for i in il)
    print(f"  {rel} | {gb(os.path.getsize(zips[rel]))} | {len(il)} | {gb(sum(i.file_size for i in il))} | {dict(cm)} | {dict(ex)}")
    if len(names)<=3: print("     e.g.", [i.filename for i in il[:3]])
print("compression totals:", dict(meth))

rows=list(csv.DictReader(open(os.path.join(ROOT,'index.csv'),encoding='utf-8')))
print(f"\n## index.csv rows: {len(rows)}  cols: {list(rows[0])}")
def split(p):
    z,_,inner=p.partition('.zip/'); return z+'.zip',inner
for col in('pdf_path','epub_path','md_path'):
    ok=esc=miss=nozip=0; ex=[]
    for r in rows:
        z,inner=split(r[col])
        cands=[k for k in names if k.endswith(z) or k.endswith(html.unescape(z))]
        if not cands: nozip+=1; continue
        s=names[cands[0]]
        if inner in s: ok+=1
        elif html.unescape(inner) in s: esc+=1
        else: miss+=1; ex.append(inner)
    print(f"  {col}: exact={ok} needs-html-unescape={esc} missing={miss} zip-not-downloaded={nozip}", ("e.g. "+ex[0]) if ex else "")

print("\n## MD corpus analysis")
sizes=[]; heads=C.Counter(); marks=C.Counter(); fm=0; tables=0
pat=re.compile(r'(?i)<!--|\{#|\bpage\b|^\s*[-–]\s*[\dixvlc]+\s*[-–]\s*$|^\s*\[\d+\]\s*$|^\f')
for rel,p in zips.items():
    if '/MD/' not in '/'+rel: continue
    z=zipfile.ZipFile(p)
    for i in z.infolist():
        if not i.filename.endswith('.md'): continue
        t=z.read(i).decode('utf-8','replace'); sizes.append(len(t))
        if t.startswith('---'): fm+=1
        for ln in t.splitlines():
            if ln.startswith('#'): heads[len(ln)-len(ln.lstrip('#'))]+=1
            elif ln.startswith('|'): tables+=1
            elif len(ln)<90 and pat.search(ln): marks[re.sub(r'\d+','#',ln.strip())[:70]]+=1
if sizes:
    print(f"  files={len(sizes)} total={gb(sum(sizes))} chars  median={int(st.median(sizes)):,} max={max(sizes):,}  yaml-frontmatter={fm}")
    print(f"  est. chunks @~2500 chars: {sum(sizes)//2500:,}   heading levels: {dict(sorted(heads.items()))}   table lines: {tables:,}")
    print("  most common page/marker-like lines (digits->#):")
    for k,v in marks.most_common(30): print(f"    {v:>8}  {k}")
else: print("  no MD zips found")

print("\n## samples")
S='/out/samples'; os.makedirs(S,exist_ok=True)
def getzip(p):
    z,inner=split(p); c=[k for k in names if k.endswith(z) or k.endswith(html.unescape(z))]
    if not c: return None,None
    s=names[c[0]]; inner=inner if inner in s else html.unescape(inner)
    return (zipfile.ZipFile(zips[c[0]]),inner) if inner in s else (None,None)
picks=[]
for want in(('historic','Doctrine'),('current','Doctrine'),('','Technical'),('','Histories')):
    for r in rows:
        if want[0] in r['collection'] and r['family'].startswith(want[1]) and r not in picks:
            z,i=getzip(r['md_path'])
            if z and 20000<z.getinfo(i).file_size<400000: picks.append(r); break
for n,r in enumerate(picks):
    print(f"  [{n}] {r['id']} | {r['designation']} | {r['title'][:60]} | {r['collection']} | {r['family']}")
    for col,ext in(('md_path','md'),('epub_path','epub'),('pdf_path','pdf')):
        z,i=getzip(r[col])
        if not z: print("     missing",ext); continue
        sz=z.getinfo(i).file_size
        if ext!='md' and sz>40e6: print(f"     skip {ext} ({gb(sz)})"); continue
        data=z.read(i); open(f"{S}/sample{n}.{ext}",'wb').write(data); print(f"     saved sample{n}.{ext} ({sz:,} B)")
        if ext=='md' and n<2:
            print("     ---- first 40 lines ----")
            for ln in data.decode('utf-8','replace').splitlines()[:40]: print("     |",ln[:160])
        if ext=='epub':
            e=zipfile.ZipFile(io.BytesIO(data)); fl=e.namelist()
            xs=[f for f in fl if f.endswith(('.xhtml','.html','.htm'))]
            allx=''.join(e.read(f).decode('utf-8','replace') for f in xs)
            npid=len(re.findall(r'id=.p(?:age)?[-_]?[0-9]+',allx))
            print(f"     epub: {len(fl)} files, {len(xs)} xhtml, page-list={'page-list' in allx}, pagebreak markers={allx.count('pagebreak')}, page-ids={npid}")
            print("     epub files e.g.:", fl[:12])
PY
echo "done -> $REPORT"; ls -la "$OUT" "$OUT/samples"
