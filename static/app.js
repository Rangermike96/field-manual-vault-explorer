// fmv-explorer front end. Hash routes:
//   #/                    home: timeline, families, most-cited
//   #/search?q=…          hybrid search, ask the vault
//   #/browse?family=…     ledger of publications
//   #/pub/<id>            one publication
//   #/read/<id>/<fmt>     reader overlay (pdf | epub | md), ?page=&q=&find=
//   #/index               indexing status and controls

const $ = (s, el = document) => el.querySelector(s);
const view = $('#view');
const readerRoot = $('#reader-root');

const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ESC[c]);
const num = (n) => (n ?? 0).toLocaleString('en-US');
const STOP = new Set('a an and are as at be by for from how i in is it of on or that the this to was what when where which who why with without do does did can should would could my me we our you your about into over under than then there their they them these those if not no'.split(' '));

async function api(path, opts = {}) {
  if (opts.method === 'POST') opts.headers = { ...(opts.headers || {}), 'x-fmv': '1' };
  const r = await fetch(path, opts);
  if (r.status === 401) { location.href = '/login'; throw new Error('Sign in required'); }
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try { const j = await r.json(); msg = j.detail || j.error || msg; } catch { /* keep */ }
    throw new Error(msg);
  }
  return r.json();
}

function parseHash() {
  const raw = location.hash.replace(/^#/, '') || '/';
  const [path, qs] = raw.split('?');
  return { parts: path.split('/').filter(Boolean).map(decodeURIComponent), params: new URLSearchParams(qs || '') };
}

const link = (path, params) => {
  const qs = new URLSearchParams(Object.entries(params || {}).filter(([, v]) => v !== '' && v != null)).toString();
  return `#${path}${qs ? '?' + qs : ''}`;
};

const statusTag = (s) => s === 'active' ? '<span class="tag active">Active</span>' : '<span class="tag superseded">Superseded</span>';
const dateText = (d) => d ? (d.length >= 7 ? new Date(d + (d.length === 7 ? '-01' : '') + 'T12:00:00').toLocaleDateString('en-US', { year: 'numeric', month: 'short' }) : d) : 'Undated';
const cover = (id, cls = 'cover') => `<img class="${cls}" loading="lazy" alt="" src="/api/thumb/${encodeURIComponent(id)}/cover.jpg" onerror="this.style.visibility='hidden'">`;

function terms(q) {
  return (q.match(/[\w][\w.\-/]*/g) || []).filter((w) => !STOP.has(w.toLowerCase()) && w.length > 1);
}

function markWords(htmlText, q) {
  const ws = terms(q).flatMap((w) => w.split(/[^\w]+/)).filter((w) => w.length > 2);
  if (!ws.length) return htmlText;
  const re = new RegExp(`\\b(${ws.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'gi');
  return htmlText.replace(/(<[^>]+>)|([^<]+)/g, (m, tag, text) => tag || text.replace(re, '<mark>$1</mark>'));
}

function snippetHtml(snip, q) {
  const s = esc(snip.replace(/\s+/g, ' ').trim());
  if (snip.includes('\u0002')) return s.replace(/\u0002/g, '<mark>').replace(/\u0003/g, '</mark>');
  return markWords(s, q);
}

// a short phrase from the snippet, used to find the same spot in EPUB and Markdown
function findPhrase(snip) {
  const clean = snip.replace(/^…\s*/, '');
  const i = clean.indexOf('\u0002');
  const words = clean.replace(/[\u0002\u0003]/g, '').split(/\s+/).filter((w) => /\w/.test(w));
  if (!words.length) return '';
  let at = 0;
  if (i >= 0) at = Math.max(0, clean.slice(0, i).split(/\s+/).filter((w) => /\w/.test(w)).length - 2);
  return words.slice(at, at + 6).join(' ').replace(/[^\w\s'’-]/g, ' ').replace(/\s+/g, ' ').trim();
}

// Long untitled items repeat a truncated title as their designation; show the title alone then.
function nameHtml(p) {
  const d = p.designation || '', t = p.title || '';
  if (t === d || (d.length > 30 && t.startsWith(d.slice(0, 24)))) return `<span class="desig">${esc(t)}</span>`;
  return `<span class="desig">${esc(d)}</span> <span class="ttl">${esc(t)}</span>`;
}

const readHref = (id, fmt, page, q, find) => link(`/read/${encodeURIComponent(id)}/${fmt}`, { page, q, find });

// ---------------------------------------------------------------- shell

let clientCfg = { ask_models: [], ask_default: '', remote: false, vectors: false };
let lastMainHash = null;

$('#q-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const q = $('#q').value.trim();
  if (q) location.hash = link('/search', { q });
});

function setNav(name) {
  document.querySelectorAll('[data-nav]').forEach((a) => a.toggleAttribute('aria-current', a.dataset.nav === name));
}

async function route() {
  const { parts, params } = parseHash();
  if (parts[0] === 'read') {
    if (lastMainHash === null) { lastMainHash = '#/pub/' + encodeURIComponent(parts[1]); await renderMain(['pub', parts[1]], new URLSearchParams()); }
    return openReader(parts[1], parts[2] || 'pdf', params);
  }
  closeReader();
  lastMainHash = location.hash || '#/';
  await renderMain(parts, params);
}

async function renderMain(parts, params) {
  const name = parts[0] || 'home';
  setNav(name);
  $('#q').value = name === 'search' ? params.get('q') || '' : '';
  stopIndexPoll();
  try {
    if (name === 'home') await home();
    else if (name === 'search') await searchView(params);
    else if (name === 'browse') await browseView(params);
    else if (name === 'pub') await pubView(parts[1]);
    else if (name === 'index') await indexView();
    else view.innerHTML = '<p class="empty">That page does not exist. <a href="#/">Go to the start page</a>.</p>';
  } catch (e) {
    view.innerHTML = `<p class="empty"><b>Something went wrong loading this page.</b><br>${esc(e.message)}</p>`;
  }
  window.scrollTo(0, 0);
}

window.addEventListener('hashchange', route);

// ---------------------------------------------------------------- home

async function home() {
  const s = await api('/api/stats');
  const t = s.totals;
  if (!t.n) {
    view.innerHTML = `<div class="empty"><b>No vault found.</b> The app could not find <code>index.csv</code> in its vault folder (<code>${esc(s.vault_dir)}</code> inside the container). Check that <code>VAULT_PATH</code> points at the folder that holds <code>index.csv</code>, <code>PDF/</code>, <code>EPUB/</code> and <code>MD/</code>, then restart the container.<br><br>The vault itself is a free download from T.REX ARMS: <a href="https://www.trex-arms.com/field-manual-vault/download">trex-arms.com/field-manual-vault/download</a>.</div>`;
    return;
  }
  $('#wm-count').textContent = `${num(t.n)} publications`;
  view.innerHTML = `
    <div class="home-head">
      <div>
        <h1>Field Manual Vault</h1>
        <p>U.S. military publications from ${t.y0} to ${t.y1}, as collected by T.REX ARMS. Search inside every page, read in PDF, EPUB or plain text, and follow what each manual cites.</p>
        <p class="small">An unofficial viewer, not affiliated with or endorsed by T.REX ARMS. Get the vault from <a href="https://www.trex-arms.com/field-manual-vault/download">trex-arms.com</a>.</p>
      </div>
      <div class="home-figures">
        <div><b>${num(t.n)}</b><span>publications</span></div>
        <div><b>${num(t.active)}</b><span>still active</span></div>
        ${t.pages ? `<div><b>${num(t.pages)}</b><span>pages indexed</span></div>` : ''}
      </div>
    </div>
    <section class="timeline">
      <h2>Editions by year</h2>
      <div class="sub">Each bar is one year of publication dates. Select a year to list its editions.</div>
      ${timelineSvg(s.years)}
      <div class="legend"><span><i style="background:var(--olive)"></i>Active</span><span><i style="background:#a4aa9c"></i>Superseded</span></div>
    </section>
    <div class="home-cols">
      <section class="panel">
        <h2>Contents</h2>
        <ul class="contents">${s.families.map((f) => `
          <li><a class="leader fam" href="${link('/browse', { family: f.family })}"><span class="t">${esc(f.family)}</span><span class="n">${num(f.n)}</span></a>
            ${f.groups.map((g) => `<a class="leader grp" href="${link('/browse', { family: f.family, grp: g.grp })}"><span class="t">${esc(g.grp)}</span><span class="n">${num(g.n)}</span></a>`).join('')}
          </li>`).join('')}
        </ul>
      </section>
      <section class="panel">
        <h2>Most cited active publications</h2>
        <p class="muted small" style="margin:0 0 6px">Counted from the citation map: how many publications in the vault reference each one.</p>
        <ol class="cited-list">${s.most_cited.map((p) => `
          <li><a href="#/pub/${encodeURIComponent(p.id)}"><span class="desig">${esc(p.designation)}</span><span class="ttl">${esc(p.title)}</span></a>
          <span class="cnt">${num(p.cited_by)} citing</span></li>`).join('')}
        </ol>
      </section>
    </div>`;
}

function timelineSvg(years) {
  if (!years.length) return '';
  const y0 = years[0].year, y1 = years[years.length - 1].year;
  const span = y1 - y0 + 1, W = 1200, H = 150, top = 8, base = 120, bw = W / span;
  const max = Math.max(...years.map((y) => y.active + y.superseded));
  const by = new Map(years.map((y) => [y.year, y]));
  let bars = '';
  for (let yr = y0; yr <= y1; yr++) {
    const d = by.get(yr);
    const x = (yr - y0) * bw;
    const tot = d ? d.active + d.superseded : 0;
    const hS = d ? (d.superseded / max) * (base - top) : 0;
    const hA = d ? (d.active / max) * (base - top) : 0;
    const label = d ? `${yr}: ${tot} edition${tot === 1 ? '' : 's'}${d.active ? `, ${d.active} active` : ''}` : `${yr}: none`;
    bars += `<g class="yr" data-y="${yr}"><title>${label}</title><rect class="hit" x="${x}" y="0" width="${bw}" height="${base}" fill="transparent"/>`
      + (hS ? `<rect class="bar-s" x="${x + 0.5}" y="${base - hS}" width="${Math.max(bw - 1, 1)}" height="${hS}"/>` : '')
      + (hA ? `<rect class="bar-a" x="${x + 0.5}" y="${base - hS - hA}" width="${Math.max(bw - 1, 1)}" height="${hA}"/>` : '')
      + '</g>';
  }
  let ticks = '';
  for (let yr = Math.ceil(y0 / 10) * 10; yr <= y1; yr += 10) {
    const x = (yr - y0) * bw;
    ticks += `<line x1="${x}" x2="${x}" y1="${base}" y2="${base + 5}" class="axis"/><text x="${x}" y="${base + 18}" text-anchor="middle">${yr}</text>`;
  }
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Number of editions per year, ${y0} to ${y1}" id="tl">${bars}<line class="axis" x1="0" x2="${W}" y1="${base}" y2="${base}"/>${ticks}</svg>`;
}

view.addEventListener('click', (e) => {
  const g = e.target.closest('#tl g.yr');
  if (g) location.hash = link('/browse', { yfrom: g.dataset.y, yto: g.dataset.y, sort: 'designation' });
});

// ---------------------------------------------------------------- search

async function searchView(params) {
  const q = params.get('q') || '';
  const mode = params.get('mode') || 'hybrid';
  const f = Object.fromEntries(['family', 'grp', 'status', 'branch', 'yfrom', 'yto'].map((k) => [k, params.get(k) || '']));
  view.innerHTML = `<p class="muted">Searching for “${esc(q)}”…</p>`;
  const d = await api(`/api/search?${new URLSearchParams({ q, mode, ...Object.fromEntries(Object.entries(f).filter(([, v]) => v)) })}`);
  const base = { q, mode, ...f };
  const facet = (key, label) => {
    const entries = Object.entries(d.facets?.[key] || {}).sort((a, b) => b[1] - a[1]);
    if (!entries.length && !f[key]) return '';
    return `<h3>${label}</h3><ul>${f[key] && !entries.find(([k]) => k === f[key]) ? `<li><a aria-current="true" href="${link('/search', { ...base, [key]: '' })}">${esc(f[key])}</a></li>` : ''}
      ${entries.map(([k, n]) => `<li><a ${f[key] === k ? 'aria-current="true"' : ''} href="${link('/search', { ...base, [key]: f[key] === k ? '' : k })}"><span>${esc(k === 'active' ? 'Active' : k === 'superseded' ? 'Superseded' : k)}</span><span class="n">${num(n)}</span></a></li>`).join('')}</ul>`;
  };
  const modeLink = (m, label) => `<a href="${link('/search', { ...base, mode: m })}" ${mode === m ? 'aria-current="true"' : ''}>${label}</a>`;
  const st = d.stats || {};
  const results = d.results || [];
  view.innerHTML = `
    <div class="with-rail">
      <aside class="rail">
        ${facet('status', 'Status')}
        ${facet('family', 'Family')}
        <h3>Edition years</h3>
        <form class="years" id="yr-form"><input name="yfrom" inputmode="numeric" placeholder="From" value="${esc(f.yfrom)}" aria-label="From year"><input name="yto" inputmode="numeric" placeholder="To" value="${esc(f.yto)}" aria-label="To year"></form>
      </aside>
      <div>
        <div class="result-head">
          <h1>${num(st.pubs)} publication${st.pubs === 1 ? '' : 's'} for “${esc(q)}”</h1>
          <span class="mode-switch" aria-label="Search method">${modeLink('hybrid', 'Words and meaning')}${modeLink('keyword', 'Exact words')}${modeLink('meaning', 'Meaning only')}</span>
          <span class="muted">${num(st.keyword)} word matches${clientCfg.vectors ? `, ${num(st.meaning)} meaning matches` : ''} in ${st.ms} ms</span>
        </div>
        ${askPanel(q, f)}
        ${results.length ? results.map((r) => resultHtml(r, q)).join('') : `<div class="empty"><b>No pages match.</b> Try fewer words, check the spelling of a designation, or remove a filter. Only indexed publications are searched inside; see <a href="#/index">Index</a>.</div>`}
      </div>
    </div>`;
  $('#yr-form').addEventListener('change', (e) => {
    const fd = new FormData(e.currentTarget);
    location.hash = link('/search', { ...base, yfrom: fd.get('yfrom'), yto: fd.get('yto') });
  });
  wireAsk(q, f);
}

function resultHtml(r, q) {
  const id = encodeURIComponent(r.id);
  const findQ = terms(q).join(' ');
  const hits = r.matches.map((p) => `
    <li class="hit">
      <a class="pg" href="${readHref(r.id, 'pdf', p.page, findQ)}" title="Open the PDF at page ${p.page}">
        <img loading="lazy" alt="" src="/api/thumb/${id}/${p.page}.jpg">p. ${p.page}</a>
      <div>
        ${p.section ? `<div class="sec">${esc(p.section)}</div>` : ''}
        <div class="excerpt">${snippetHtml(p.snip, q)}<span class="via">${p.via.includes('keyword') ? (p.via.includes('meaning') ? 'words + meaning' : 'words') : 'meaning'}</span></div>
        <div class="small muted">Same passage in <a href="${readHref(r.id, 'epub', p.page, findQ, findPhrase(p.snip))}">EPUB</a> or <a href="${readHref(r.id, 'md', p.page, findQ, findPhrase(p.snip))}">plain text</a></div>
      </div>
    </li>`).join('');
  return `
    <article class="result">
      <a href="#/pub/${id}">${cover(r.id)}</a>
      <div>
        ${r.exact ? '<div class="exact-note">Designation match</div>' : ''}
        <h2><a href="#/pub/${id}">${nameHtml(r)}</a></h2>
        <div class="meta">${statusTag(r.status)}${esc(dateText(r.edition_date))}, ${esc(r.family)} / ${esc(r.grp)}${r.pages ? `, ${num(r.pages)} pages` : ''}</div>
        ${hits ? `<ul class="hits">${hits}</ul>` : ''}
        <div class="btn-row">
          <a class="btn" href="${readHref(r.id, 'pdf', r.matches[0]?.page || 1, findQ)}">Read PDF</a>
          <a class="btn" href="/api/file/${id}.pdf?dl=1">Download PDF</a>
          ${r.hits > r.matches.length ? `<a class="more" href="#/pub/${id}" style="align-self:center">${num(r.hits - r.matches.length)} more matching page${r.hits - r.matches.length === 1 ? '' : 's'}</a>` : ''}
        </div>
      </div>
    </article>`;
}

// ---------------------------------------------------------------- ask the vault

function askPanel(q, f) {
  if (!clientCfg.ask_models.length) return '';
  if (clientCfg.remote && !clientCfg.remote_ask) return '';
  return `
    <section class="ask" id="ask">
      <div class="ask-top">
        <b>Ask the vault</b>
        <span class="muted small">A local model reads the best matching pages and answers with page references.</span>
        ${clientCfg.ask_models.length > 1 ? `<select id="ask-model" aria-label="Answer model">${clientCfg.ask_models.map((m) => `<option ${m === clientCfg.ask_default ? 'selected' : ''}>${esc(m)}</option>`).join('')}</select>` : ''}
        <button class="btn primary" id="ask-go">Write an answer</button>
      </div>
      <div class="ask-body" id="ask-body" hidden></div>
      <div class="ask-sources" id="ask-src" hidden></div>
    </section>`;
}

function answerHtml(text, sources, q) {
  const findQ = terms(q).join(' ');
  const cite = (n) => {
    const s = sources[n - 1];
    return s ? `<a class="cite" href="${readHref(s.pub_id, 'pdf', s.page, findQ)}" title="${esc(s.designation)}, page ${s.page}">${n}</a>` : `[${n}]`;
  };
  const inline = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/\[(\d{1,2})\]/g, (m, n) => cite(+n));
  const blocks = text.trim().split(/\n{2,}/);
  return blocks.map((b) => {
    const lines = b.split('\n');
    if (lines.every((l) => /^\s*([-*]|\d+\.)\s+/.test(l))) return `<ul>${lines.map((l) => `<li>${inline(l.replace(/^\s*([-*]|\d+\.)\s+/, ''))}</li>`).join('')}</ul>`;
    return `<p>${lines.map(inline).join('<br>')}</p>`;
  }).join('');
}

function wireAsk(q, f) {
  const go = $('#ask-go');
  if (!go) return;
  go.addEventListener('click', async () => {
    const body = $('#ask-body'), src = $('#ask-src');
    body.hidden = false; src.hidden = true;
    body.innerHTML = '<p class="working">Reading the best matching pages…</p>';
    go.disabled = true;
    let text = '', sources = [], failed = false;
    try {
      const r = await fetch('/api/ask', { method: 'POST', headers: { 'content-type': 'application/json', 'x-fmv': '1' },
        body: JSON.stringify({ q, filters: f, model: $('#ask-model')?.value }) });
      if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail; } catch { /* keep */ } throw new Error(m); }
      const rd = r.body.getReader(); const dec = new TextDecoder(); let buf = '';
      for (;;) {
        const { done, value } = await rd.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf('\n')) >= 0) {
          const line = buf.slice(0, i); buf = buf.slice(i + 1);
          if (!line.trim()) continue;
          const m = JSON.parse(line);
          if (m.type === 'sources') {
            sources = m.sources;
            if (sources.length) {
              src.hidden = false;
              src.innerHTML = `<span class="muted">Pages the answer was written from:</span><ol>${sources.map((s) => `<li><a href="${readHref(s.pub_id, 'pdf', s.page, terms(q).join(' '))}"><b>${esc(s.designation)}</b>, p. ${s.page}</a> <span class="muted">${esc(s.title === s.designation ? '' : s.title)}${s.status === 'superseded' ? ' (superseded)' : ''}</span></li>`).join('')}</ol>`;
            }
          } else if (m.type === 'token') {
            text += m.t;
            body.innerHTML = answerHtml(text, sources, q);
          } else if (m.type === 'error') {
            failed = true;
            body.innerHTML = (text ? answerHtml(text, sources, q) : '') + `<p class="err">${esc(m.error)}</p>`;
          }
        }
      }
      if (!text && !failed) body.innerHTML = '<p class="err">The model returned an empty answer. Try again, or try another model.</p>';
    } catch (e) {
      body.innerHTML = `<p class="err">No answer: ${esc(e.message)}</p>`;
    } finally {
      go.disabled = false;
      go.textContent = 'Write it again';
    }
  });
}

// ---------------------------------------------------------------- browse

let statsCache = null;
async function getStats() { return statsCache || (statsCache = await api('/api/stats')); }

async function browseView(params) {
  const s = await getStats();
  const f = Object.fromEntries(['family', 'grp', 'status', 'branch', 'yfrom', 'yto', 'q', 'sort'].map((k) => [k, params.get(k) || '']));
  const fam = s.families.find((x) => x.family === f.family);
  const opt = (v, label, cur) => `<option value="${esc(v)}" ${v === cur ? 'selected' : ''}>${esc(label)}</option>`;
  view.innerHTML = `
    <div class="with-rail">
      <form class="rail" id="bf">
        <h3>Family</h3><select name="family">${opt('', 'All families', f.family)}${s.families.map((x) => opt(x.family, `${x.family} (${x.n})`, f.family)).join('')}</select>
        ${fam ? `<h3>Topic</h3><select name="grp">${opt('', 'All topics', f.grp)}${fam.groups.map((g) => opt(g.grp, `${g.grp} (${g.n})`, f.grp)).join('')}</select>` : ''}
        <h3>Status</h3><select name="status">${opt('', 'Active and superseded', f.status)}${opt('active', 'Active only', f.status)}${opt('superseded', 'Superseded only', f.status)}</select>
        <h3>Branch</h3><select name="branch">${opt('', 'All branches', f.branch)}${[['army', 'Army'], ['joint', 'Joint'], ['usmc', 'Marine Corps'], ['navy', 'Navy'], ['af', 'Air Force']].map(([v, l]) => opt(v, l, f.branch)).join('')}</select>
        <h3>Edition years</h3><div class="years"><input name="yfrom" inputmode="numeric" placeholder="From" value="${esc(f.yfrom)}" aria-label="From year"><input name="yto" inputmode="numeric" placeholder="To" value="${esc(f.yto)}" aria-label="To year"></div>
        <h3>Sort</h3><select name="sort">${opt('designation', 'Designation', f.sort || 'designation')}${opt('newest', 'Newest first', f.sort)}${opt('oldest', 'Oldest first', f.sort)}${opt('cited', 'Most cited', f.sort)}</select>
      </form>
      <div>
        <div class="result-head"><h1 id="b-count">Publications</h1>
          <input form="bf" name="q" type="search" value="${esc(f.q)}" placeholder="Filter by designation or title" style="height:32px;padding:0 10px;border:1px solid var(--rule-strong);border-radius:3px;background:var(--sheet);min-width:260px"></div>
        <table class="ledger"><thead><tr><th>Designation</th><th>Title</th><th class="hide-sm">Edition</th><th>Status</th><th class="num hide-sm">Pages</th><th class="num hide-sm">Cited by</th></tr></thead><tbody id="b-rows"></tbody></table>
        <p><button class="btn show-more" id="b-more" hidden>Show 60 more</button></p>
      </div>
    </div>`;
  const form = $('#bf');
  form.addEventListener('change', (e) => {
    const fd = Object.fromEntries(new FormData(form));
    if (e.target.name === 'family') fd.grp = '';
    location.hash = link('/browse', fd);
  });
  let offset = 0;
  const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v));
  const load = async () => {
    const d = await api(`/api/browse?${qs}&offset=${offset}&limit=60`);
    $('#b-count').textContent = `${num(d.total)} publication${d.total === 1 ? '' : 's'}`;
    $('#b-rows').insertAdjacentHTML('beforeend', d.results.map((p) => `
      <tr><td class="d"><a class="desig" href="#/pub/${encodeURIComponent(p.id)}">${esc(p.designation.length > 28 ? p.designation.slice(0, 27) + '…' : p.designation)}</a></td>
      <td><a href="#/pub/${encodeURIComponent(p.id)}">${esc(p.title)}</a></td>
      <td class="hide-sm d">${esc(dateText(p.edition_date))}</td><td>${statusTag(p.status)}</td>
      <td class="num hide-sm">${p.pages ? num(p.pages) : ''}</td><td class="num hide-sm">${p.cited_by ? num(p.cited_by) : ''}</td></tr>`).join(''));
    offset += d.results.length;
    $('#b-more').hidden = offset >= d.total;
  };
  $('#b-more').addEventListener('click', load);
  await load();
}

// ---------------------------------------------------------------- publication

async function pubView(id) {
  const p = await api(`/api/pub/${encodeURIComponent(id)}`);
  const eid = encodeURIComponent(p.id);
  const fmt = (k, label) => p.formats[k]
    ? `<a class="btn ${k === 'pdf' ? 'primary' : ''}" href="${readHref(p.id, k, 1)}">Read ${label}</a>`
    : `<button class="btn" disabled title="This zip is not in the vault folder">${label} missing</button>`;
  const held = p.cites.filter((c) => c.target);
  const notHeld = p.cites.filter((c) => !c.target);
  view.innerHTML = `
    <div class="pub-head">
      ${cover(p.id)}
      <div>
        ${p.designation.length > 30 && p.title.startsWith(p.designation.slice(0, 24))
          ? `<h1 style="font-family:var(--sans);font-weight:700">${esc(p.title)}</h1>`
          : `<span class="desig">${esc(p.designation)}</span>${p.title !== p.designation ? `<h1>${esc(p.title)}</h1>` : '<div style="height:12px"></div>'}`}
        <dl class="facts">
          <dt>Status</dt><dd>${statusTag(p.status)}</dd>
          <dt>Edition</dt><dd>${esc(dateText(p.edition_date))}</dd>
          <dt>Filed under</dt><dd><a href="${link('/browse', { family: p.family })}">${esc(p.family)}</a> / <a href="${link('/browse', { family: p.family, grp: p.grp })}">${esc(p.grp)}</a></dd>
          <dt>Branch and type</dt><dd>${esc(p.branch.toUpperCase() === 'AF' ? 'Air Force' : p.branch.charAt(0).toUpperCase() + p.branch.slice(1))}, ${esc(p.pub_type)}</dd>
          ${p.pages ? `<dt>Pages</dt><dd>${num(p.pages)}</dd>` : '<dt>Pages</dt><dd class="muted">Not indexed yet</dd>'}
          <dt>Cited by</dt><dd>${num(p.cited_by_list.length)} publication${p.cited_by_list.length === 1 ? '' : 's'} in the vault</dd>
        </dl>
        <div class="btn-row">${fmt('pdf', 'PDF')}${fmt('epub', 'EPUB')}${fmt('md', 'text')}</div>
        <div class="btn-row" style="margin-top:8px">
          ${['pdf', 'epub', 'md'].filter((k) => p.formats[k]).map((k) => `<a class="small" href="/api/file/${eid}.${k}?dl=1">Download ${k === 'md' ? 'Markdown' : k.toUpperCase()}</a>`).join('<span class="muted small">|</span>')}
        </div>
      </div>
    </div>
    <div class="pub-body">
      <div>
        ${p.outline.length ? `<section><h2>Contents</h2><div class="outline">${p.outline.map((o) => {
          const lv2 = o.section.includes(' › ');
          const label = lv2 ? o.section.split(' › ').pop() : o.section;
          return `<a class="leader ${lv2 ? 'lv2' : ''}" href="${readHref(p.id, 'pdf', o.page)}"><span class="t">${esc(label)}</span><span class="n">${o.page}</span></a>`;
        }).join('')}</div></section>` : ''}
        <section><h2>Cites ${num(p.cites.length)} publications</h2>
          ${p.cites.length ? `<ul class="refs">${held.map((c) => `<li><span><a href="#/pub/${encodeURIComponent(c.target)}"><b>${esc(c.cited)}</b></a> ${esc(c.target_title || '')}</span><span class="x">${c.mentions}×</span></li>`).join('')}
          ${notHeld.slice(0, 60).map((c) => `<li class="not-held"><span><b>${esc(c.cited)}</b> ${esc(c.des_title || '')} <span class="x">not in the vault</span></span><span class="x">${c.mentions}×</span></li>`).join('')}</ul>`
          : '<p class="muted">No citations were found in this publication’s text.</p>'}
        </section>
      </div>
      <div>
        <section><h2>Editions of ${esc(p.designation)}</h2>
          <ul class="refs">${p.editions.map((e) => `<li><span>${e.id === p.id ? `<b>${esc(dateText(e.edition_date))}</b> (this edition)` : `<a href="#/pub/${encodeURIComponent(e.id)}">${esc(dateText(e.edition_date))}</a>`} <span class="muted small">${esc(e.title === e.designation ? '' : e.title)}</span></span><span>${statusTag(e.status)}</span></li>`).join('')}</ul>
        </section>
        <section><h2>Cited by</h2>
          ${p.cited_by_list.length ? `<ul class="refs">${p.cited_by_list.map((c) => `<li><span><a href="#/pub/${encodeURIComponent(c.id)}"><b>${esc(c.designation)}</b></a> ${esc(c.title === c.designation ? '' : c.title)} <span class="muted small">${esc(dateText(c.edition_date))}</span></span><span class="x">${c.mentions}×</span></li>`).join('')}</ul>`
          : '<p class="muted">No publication in the vault cites this edition.</p>'}
        </section>
      </div>
    </div>`;
}

// ---------------------------------------------------------------- reader

let readerState = null;

function closeReader() {
  if (!readerState) return;
  readerState.cleanup?.();
  readerRoot.innerHTML = '';
  document.body.classList.remove('reading');
  readerState = null;
}

async function openReader(id, fmt, params) {
  const page = params.get('page') || '1', q = params.get('q') || '', find = params.get('find') || '';
  const meta = readerState?.id === id ? readerState.meta : await api(`/api/pub/${encodeURIComponent(id)}`);
  closeReader();
  document.body.classList.add('reading');
  const eid = encodeURIComponent(id);
  const tab = (k, label) => meta.formats[k] ? `<a href="${readHref(id, k, page, q, find)}" ${k === fmt ? 'aria-current="true"' : ''}>${label}</a>` : '';
  readerRoot.innerHTML = `
    <div class="reader" role="dialog" aria-label="Reader">
      <div>
        <div class="reader-bar">
          <a class="back" href="${lastMainHash && !lastMainHash.startsWith('#/read') ? lastMainHash : '#/pub/' + eid}">Close</a>
          <span class="ttl"><b>${esc(meta.designation)}</b>${esc(meta.title === meta.designation ? '' : meta.title)}</span>
          <span class="fmt-tabs">${tab('pdf', 'PDF')}${tab('epub', 'EPUB')}${tab('md', 'Text')}</span>
          <a class="btn" href="/api/file/${eid}.${fmt}?dl=1">Download</a>
        </div>
        <div class="reader-msg" id="r-msg" hidden></div>
      </div>
      <div id="r-body" style="min-height:0"></div>
    </div>`;
  readerState = { id, meta, cleanup: null };
  const body = $('#r-body');
  if (!meta.formats[fmt]) { body.innerHTML = `<p class="empty">The ${fmt.toUpperCase()} zip for this publication is not in the vault folder.</p>`; return; }
  if (fmt === 'pdf') {
    const file = encodeURIComponent(`/api/file/${eid}.pdf`);
    const hash = new URLSearchParams({ page, pagemode: 'none' });
    if (q) hash.set('search', q);
    body.innerHTML = `<iframe class="reader-frame" title="PDF reader" src="/static/vendor/pdfjs/web/viewer.html?file=${file}#${hash}"></iframe>`;
  } else if (fmt === 'epub') {
    await openEpub(body, eid, find, q);
  } else {
    await openMd(body, eid, find, q);
  }
  const onKey = (e) => { if (e.key === 'Escape') location.hash = $('.reader .back').getAttribute('href'); };
  document.addEventListener('keydown', onKey);
  const prev = readerState.cleanup;
  readerState.cleanup = () => { prev?.(); document.removeEventListener('keydown', onKey); };
}

function embedNotice(d) {
  const e = d.embeddings || {};
  const fp = e.stored;
  const built = fp ? `Meaning vectors: ${num(e.vectors)}, built with <b>${esc(fp.model)}</b> (${fp.dim} dimensions).` : '';
  if (e.state === 'mismatch' || e.state === 'changed') {
    return `<div class="progress" style="border-color:var(--alert)">
      <b>Meaning search is switched off.</b>
      <p class="note" style="margin:6px 0 10px">${esc(e.message)}</p>
      <div class="btn-row">
        ${e.state === 'changed' ? '<button class="btn" data-act="accept-model" data-confirm="accept" data-warn="Click again to keep the existing vectors with the updated model">Accept the updated model</button>' : ''}
        <button class="btn" data-act="rebuild-vectors" data-confirm="rebuild" data-warn="Click again to delete ${num(e.vectors)} vectors and rebuild them">Rebuild meaning search</button>
      </div>
      <p class="note small" style="margin:8px 0 0">Rebuilding deletes the stored vectors and makes them again with the configured model, which takes hours of GPU time. Page text and keyword search are not affected.</p>
    </div>`;
  }
  if (e.state === 'unknown') return `<p class="note">${esc(e.message || '')} ${built}</p>`;
  return built ? `<p class="note">${built}</p>` : '';
}

function readerNote(text) { const m = $('#r-msg'); if (m) { m.hidden = !text; m.textContent = text || ''; } }

async function openEpub(body, eid, find, q) {
  body.innerHTML = '<div class="epub-wrap"><button class="turn" id="e-prev" aria-label="Previous page">‹</button><div id="e-host" style="min-height:0;height:100%"></div><button class="turn" id="e-next" aria-label="Next page">›</button><div class="epub-foot" id="e-foot"></div></div>';
  readerNote('Opening the EPUB…');
  await import('/static/vendor/foliate/view.js');
  const v = document.createElement('foliate-view');
  v.style.height = '100%';
  $('#e-host').append(v);
  await v.open(`/api/file/${eid}.epub`);
  v.renderer.setAttribute('flow', 'paginated');
  v.renderer.setAttribute('max-inline-size', '720px');
  v.renderer.setStyles?.(`html { color-scheme: light; } body { font-family: "Source Serif 4", Georgia, serif; line-height: 1.55; } p, li { text-align: start; hyphens: auto; }`);
  v.addEventListener('relocate', (e) => {
    const { fraction, tocItem } = e.detail;
    $('#e-foot').textContent = `${tocItem?.label ? tocItem.label.trim() + ' — ' : ''}${Math.round((fraction || 0) * 100)}%`;
  });
  $('#e-prev').onclick = () => v.goLeft();
  $('#e-next').onclick = () => v.goRight();
  const onKey = (e) => { if (e.key === 'ArrowLeft') v.goLeft(); if (e.key === 'ArrowRight') v.goRight(); };
  document.addEventListener('keydown', onKey);
  readerState.cleanup = () => document.removeEventListener('keydown', onKey);
  await v.renderer.next();
  readerNote('');
  const tries = [find, terms(q).sort((a, b) => b.length - a.length)[0]].filter(Boolean);
  for (const query of tries) {
    readerNote(`Looking for “${query}” in the book…`);
    let hit = null;
    for await (const r of v.search({ query, matchCase: false, matchWholeWords: false })) {
      if (r === 'done') break;
      if (r.subitems?.length) { hit = r.subitems[0].cfi; break; }
    }
    if (hit) { await v.goTo(hit); readerNote(''); return; }
  }
  readerNote(tries.length ? 'That passage was not found in the EPUB; showing the start of the book.' : '');
}

async function openMd(body, eid, find, q) {
  const [{ marked }, text] = await Promise.all([import('/static/vendor/marked.esm.js'), fetch(`/api/file/${eid}.md`).then((r) => r.text())]);
  const src = text.replace(/^\uFEFF?---\r?\n[\s\S]*?\r?\n---\r?\n/, '');
  body.innerHTML = '<div class="md-wrap" id="md-wrap"><div class="md-grid"><nav class="md-toc" id="md-toc" aria-label="Headings"></nav><article class="md-text" id="md-text"></article></div></div>';
  const art = $('#md-text');
  art.innerHTML = marked.parse(src, { gfm: true });
  art.querySelectorAll('script, iframe, object, embed, form, base, meta, link, style').forEach((n) => n.remove());
  art.querySelectorAll('*').forEach((n) => [...n.attributes].forEach((a) => {
    if (/^on/i.test(a.name) || a.name === 'srcdoc' || (/^(href|src|xlink:href|action|formaction)$/i.test(a.name) && /^\s*(javascript|data|vbscript):/i.test(a.value))) n.removeAttribute(a.name);
  }));
  const heads = [...art.querySelectorAll('h1, h2, h3')];
  heads.forEach((h, i) => { h.id = `h-${i}`; });
  $('#md-toc').innerHTML = heads.filter((h) => h.textContent.trim().length > 2).slice(0, 400)
    .map((h) => `<a class="${h.tagName.toLowerCase()}" href="#" data-h="${h.id}">${esc(h.textContent.trim().slice(0, 90))}</a>`).join('');
  $('#md-toc').addEventListener('click', (e) => {
    const a = e.target.closest('a[data-h]');
    if (a) { e.preventDefault(); document.getElementById(a.dataset.h)?.scrollIntoView({ block: 'start' }); }
  });
  const words = (find || terms(q).join(' ')).toLowerCase().split(/\s+/).filter((w) => w.length > 2);
  if (!words.length) return;
  let best = null, bestScore = 0;
  for (const el of art.querySelectorAll('p, li, td, h1, h2, h3, blockquote')) {
    const t = el.textContent.toLowerCase();
    let s = 0;
    for (const w of words) if (t.includes(w)) s++;
    if (find && t.replace(/\s+/g, ' ').includes(find.toLowerCase())) s += 10;
    if (s > bestScore) { best = el; bestScore = s; }
  }
  if (best && bestScore >= Math.min(2, words.length)) {
    best.classList.add('flash');
    best.scrollIntoView({ block: 'center' });
    setTimeout(() => best.classList.remove('flash'), 100);
  } else readerNote('That passage was not found in the text version; showing the start.');
}

// ---------------------------------------------------------------- index page

let pollTimer = null;
function stopIndexPoll() { clearTimeout(pollTimer); pollTimer = null; }

const dur = (s) => s == null ? '' : s > 5400 ? `${Math.round(s / 3600)} h` : s > 90 ? `${Math.round(s / 60)} min` : `${s} s`;
const gb = (b) => b > 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.round(b / 1e6)} MB`;

async function indexView() {
  const draw = async () => {
    const d = await api('/api/index');
    const r = d.runner;
    const busy = r.state === 'running' || r.state === 'paused';
    const pct = r.total ? Math.round((r.done / r.total) * 100) : 0;
    const o = d.ollama;
    view.innerHTML = `
      <div class="result-head"><h1>Index</h1></div>
      <p class="note">Indexing reads every page of every PDF once. The first pass stores page text for keyword search, which works without the GPU. The second pass sends that text to <b>${esc(d.models.embed)}</b> in Ollama so searches also match by meaning. Both passes skip what is already done, so you can stop and resume at any time.</p>
      ${busy || r.message ? `<div class="progress">
        <div class="line"><b>${r.state === 'paused' ? 'Paused' : r.step === 'text' ? 'Reading page text' : 'Building meaning search'}</b>
          <span>${esc(r.scope === 'all' ? 'whole vault' : r.scope)}</span>
          <span class="muted">${num(r.done)} of ${num(r.total)} publications${r.eta_s ? `, about ${dur(r.eta_s)} left` : ''}</span>
          ${r.current ? `<span class="muted">Now: ${esc(r.current)}</span>` : ''}</div>
        ${busy ? `<div class="meter"><i style="width:${pct}%"></i></div>` : ''}
        ${r.message ? `<p class="err" style="color:var(--alert);margin:6px 0 0">${esc(r.message)}</p>` : ''}
        <div class="btn-row" style="margin-top:8px">
          ${r.state === 'running' ? '<button class="btn" data-act="pause">Pause</button>' : ''}
          ${r.state === 'paused' ? '<button class="btn primary" data-act="resume">Resume</button>' : ''}
          ${busy ? '<button class="btn" data-act="cancel">Stop</button>' : ''}
        </div>
        ${r.errors?.length ? `<details style="margin-top:8px"><summary class="small">${r.errors.length} publication${r.errors.length === 1 ? '' : 's'} could not be read</summary><ul class="errlist">${r.errors.map((e) => `<li>${esc(e)}</li>`).join('')}</ul></details>` : ''}
      </div>` : ''}
      ${embedNotice(d)}
      ${d.held_removals?.length ? `<div class="progress" style="border-color:var(--alert)">
        <b>${num(d.held_removals.length)} publications are no longer listed in index.csv.</b>
        <p class="note" style="margin:6px 0 10px">That is more than a normal vault release removes, so their index is being kept. If the vault folder or index.csv is wrong, fix it and press Re-read index.csv. If the new release really dropped them, remove their index.</p>
        <button class="btn" data-act="remove-missing" data-confirm="remove" data-warn="Click again to delete the index for ${num(d.held_removals.length)} publications">Remove their index</button>
      </div>` : ''}
      <div class="idx-actions">
        <button class="btn primary" data-act="start" data-scope="all" ${busy ? 'disabled' : ''}>Index the whole vault</button>
        <button class="btn" data-act="start" data-scope="all" data-steps="text" ${busy ? 'disabled' : ''}>Page text only (no GPU)</button>
        <button class="btn" data-act="rescan" title="Reloads the catalog and retries publications that could not be read">Re-read index.csv</button>
        <span class="muted small">Ollama ${o.ok ? `connected${o.embed ? '' : `, but <b>${esc(d.models.embed)}</b> is not pulled`}` : `<b style="color:var(--alert)">not reachable</b>`}. Database ${gb(d.db_bytes)}: ${num(d.counts.pages)} pages, ${num(d.counts.vectors)} of ${num(d.counts.chunks)} passages with meaning vectors.</span>
      </div>
      <table class="ledger">
        <thead><tr><th>Family</th><th class="num">In vault folder</th><th class="num">Page text</th><th class="num">Meaning</th><th>Coverage</th><th></th></tr></thead>
        <tbody>${d.families.map((f) => `<tr>
          <td><b>${esc(f.family)}</b></td><td class="num">${num(f.present)} of ${num(f.n)}</td>
          <td class="num">${num(f.text)}${f.errors ? `<br><span class="small" style="color:var(--alert)" title="Skipped; press Re-read index.csv to retry them">${num(f.errors)} unreadable</span>` : ''}</td><td class="num">${num(f.vec)}</td>
          <td><span class="cov-bar" title="Page text ${f.text}, meaning ${f.vec}, of ${f.present} present"><i class="v" style="width:${f.present ? (f.vec / f.present) * 100 : 0}%"></i><i class="t" style="width:${f.present ? ((f.text - f.vec) / f.present) * 100 : 0}%"></i></span></td>
          <td>${f.present && (f.text + (f.errors || 0) < f.present || f.vec < f.text) ? `<button class="btn" data-act="start" data-scope="${esc(f.family)}" ${busy ? 'disabled' : ''}>Index this family</button>` : f.present ? '<span class="muted small">Done</span>' : '<span class="muted small">No zips</span>'}</td></tr>`).join('')}
        </tbody>
      </table>
      <p class="note" style="margin-top:14px">Publications whose zip is not in the vault folder are listed and browsable, but have no pages to search or read.</p>`;
    $('#idx-dot').classList.toggle('run', r.state === 'running');
    pollTimer = setTimeout(draw, busy ? 2000 : 8000);
  };
  view.onclick = async (e) => {
    const b = e.target.closest('[data-act]');
    if (!b || location.hash !== '#/index') return;
    const act = b.dataset.act;
    if (b.dataset.confirm && !b.dataset.armed) {
      // destructive actions take two clicks
      b.dataset.armed = '1';
      b.textContent = b.dataset.warn;
      b.classList.add('primary');
      stopIndexPoll();
      setTimeout(() => { if (location.hash === '#/index') draw(); }, 8000);
      return;
    }
    const body = act === 'start' ? JSON.stringify({ scope: b.dataset.scope, steps: b.dataset.steps ? [b.dataset.steps] : ['text', 'vectors'] })
      : b.dataset.confirm ? JSON.stringify({ confirm: b.dataset.confirm }) : undefined;
    b.disabled = true;
    try { await api(`/api/index/${act}`, { method: 'POST', headers: body ? { 'content-type': 'application/json' } : {}, body }); }
    catch (err) { alert(err.message); }
    stopIndexPoll(); await draw();
  };
  await draw();
}

// ---------------------------------------------------------------- boot

(async () => {
  try { clientCfg = await api('/api/config'); } catch { /* defaults */ }
  if (!clientCfg.can_index) document.querySelector('[data-nav="index"]').hidden = true;
  if (clientCfg.signed_in) document.querySelector('.bar nav').insertAdjacentHTML('beforeend', '<a href="/logout">Sign out</a>');
  route();
  const dot = async () => {
    try { const d = await api('/api/index'); $('#idx-dot').classList.toggle('run', d.runner.state === 'running'); } catch { /* ignore */ }
    setTimeout(dot, 15000);
  };
  if (clientCfg.can_index) dot();
})();
