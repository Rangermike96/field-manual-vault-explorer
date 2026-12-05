# Field Manual Vault Explorer

A self-hosted web app for the [T.REX ARMS Field Manual Vault](https://www.trex-arms.com/field-manual-vault/download): 6,472 U.S. military publications from 1884 to today. It lets you search inside every page, open the PDF on the page that matched, read in EPUB or plain text, download any format, follow which manuals cite which, and ask a local AI model questions that are answered with page references.

It runs as one Docker container. It reads the vault zips in place, read-only, and keeps its own index beside them. The AI features use an [Ollama](https://ollama.com) server you already run; nothing leaves your network.

> **Unofficial.** This project is not affiliated with or endorsed by T.REX ARMS. It contains no publications or vault data: download the vault yourself from T.REX ARMS.

![Search results with page thumbnails and highlighted excerpts](docs/screenshots/search.png)

| Home | Publication | Phone |
| --- | --- | --- |
| ![Home page with editions-by-year chart and contents](docs/screenshots/home.png) | ![Publication page with contents, editions and citations](docs/screenshots/publication.png) | ![Search on a phone](docs/screenshots/phone.png) |

## What it does

- **Search inside every page.** Keyword search over the text of every PDF page, combined with meaning search, so both "FM 3-21.8" and "how do I cross a river without a bridge" find the right pages. Results are grouped by publication and show page thumbnails, chapter names and highlighted excerpts.
- **Jump to the page.** A result opens the PDF on the matching page with your words highlighted. The EPUB and plain-text versions open at the same passage.
- **Ask the vault.** A local model reads the best matching pages and writes a short answer; every claim links to its publication and page.
- **Browse.** By family, topic, branch, status and year, with an editions-by-year chart, a contents listing and the most-cited active publications.
- **Editions and citations.** Each publication lists its other editions, what it cites, and what cites it, from the vault's citation map.
- **Downloads.** PDF, EPUB or Markdown for any publication.
- **Light on resources.** Near-idle at rest; capped at 2 GB RAM and 2 CPU cores by default while indexing (adjustable); no GPU of its own.
- **Private by default.** Optional sign-in with a password, with your home network exempt if you like; see [Security](#security).

## Requirements

- **The vault.** Download it from [trex-arms.com/field-manual-vault/download](https://www.trex-arms.com/field-manual-vault/download): the main torrent (about 108 GB, with `PDF/`, `EPUB/`, `MD/`, `citation-map/` and `index.csv`). Keep the zips as they are; do not extract them. You can leave out families you don't want; they will show as listed but unreadable.
- **Docker** with Compose.
- **About 5–7 GB** for the index, preferably on an SSD.
- **Optional: Ollama** with `nomic-embed-text` for meaning search, and a small chat model such as `qwen3:4b-instruct-2507` for answers. Without Ollama, keyword search, browsing, reading and downloads all work.

## Install

### Docker Compose (any machine)

Works on Linux, Windows and macOS (Docker Desktop), NAS units that run Docker, and ARM boards such as a Raspberry Pi 4 or 5. The image is published for `linux/amd64` and `linux/arm64`.

```bash
git clone https://github.com/Rangermike96/field-manual-vault-explorer.git
cd field-manual-vault-explorer
cp .env.example .env
nano .env                    # set VAULT_PATH; check PUID/PGID (`id -u`, `id -g`) and CPU_LIMIT (`nproc`)
mkdir -p data                # the default APPDATA_PATH; it must be writable by PUID:PGID
docker compose pull          # use the published image
docker compose up -d         # or: docker compose up -d --build   to build from source
```

Then pull the models in Ollama (`ollama pull nomic-embed-text` and `ollama pull qwen3:4b-instruct-2507`) and open `http://localhost:18473`, or the server's address from another device. If Ollama runs on a different machine, set `OLLAMA_URL` to its address.

On Windows and macOS, keep the vault on a local drive rather than a network share; Docker Desktop reads network drives slowly.

### Unraid

Use the template in [`unraid/field-manual-vault-explorer.xml`](unraid/field-manual-vault-explorer.xml) (copy it to `/boot/config/plugins/dockerMan/templates-user/`, then **Add Container** and pick it). It already uses Unraid's 99:100 user. Or use the Compose steps above with the Compose Manager plugin, setting `PUID=99`, `PGID=100` and `APPDATA_PATH=/mnt/user/appdata/fmv-explorer`. Keep the app data folder on a cache pool. For the vault folder, a direct `/mnt/cache/...` or `/mnt/diskN/...` path, or an exclusive share, reads faster than `/mnt/user/...`.

## First run: indexing

Open **Index** in the top bar. Indexing reads every page once in two passes:

| Pass | What it does | Uses | Whole vault |
| --- | --- | --- | --- |
| Page text | Stores page text for keyword search, chapter names from PDF bookmarks, and cover thumbnails | Up to `CPU_LIMIT` cores at low priority | Roughly 30–90 minutes, depending on disk speed and cores |
| Meaning | Sends about 1 million passages to `nomic-embed-text` in Ollama | One GPU, about 0.5 GB VRAM | Several hours on an older GPU; the Index page shows a live estimate |

Start with one family (**Index this family** on *Doctrine & Field Manuals*), try some searches, then index the rest. Both passes can be paused and resumed; finished work is never redone, and a run interrupted by a restart or update continues by itself when the container starts again. Publications become searchable as soon as their page text is stored. **Page text only (no GPU)** indexes for keyword search alone.

**Choose your embedding model before the meaning pass.** Vectors from different models can't be mixed, so changing `EMBED_MODEL` later means rebuilding meaning search from scratch. See [Choosing an embedding model](#choosing-an-embedding-model).

## Choosing an embedding model

The embedding model turns each passage into numbers that capture its meaning; it runs once over the whole vault and again for every question. `nomic-embed-text` is the default and a good balance for this collection. All of these are in the Ollama library (`ollama pull <name>`), and the app knows each one's prompt format:

| Model | Size | Speed vs. nomic (rough) | Retrieval quality | Notes |
| --- | --- | --- | --- | --- |
| `all-minilm` | 23M | about 5× faster | Lowest | Only reads about 256 words of each passage, so long passages are cut short |
| `snowflake-arctic-embed:33m` | 33M | about 4× faster | Fair | Good choice for CPU-only or very slow machines |
| `nomic-embed-text` | 137M | baseline | Good | Default; stored at 512 dimensions to keep the index small |
| `embeddinggemma` | 300M | about 2× slower | Good to very good | Google's small embedding model |
| `mxbai-embed-large` | 335M | about 2–3× slower | Very good | Strong English retrieval |
| `qwen3-embedding:0.6b` | 600M | about 4–5× slower | Best of these | Best results if you can spare the GPU time |

Speeds scale roughly with model size and vary with your GPU. As a guide, `nomic-embed-text` on an older datacenter GPU (Tesla P100) takes several hours for the whole vault; the Index page shows a live estimate after a few publications. The answer model (`ASK_MODEL`) is separate and can be changed at any time.

## Your index and keeping it safe

Everything the app builds lives in one SQLite database, `fmv.db`, in your app data folder (`APPDATA_PATH`), next to its thumbnails. Ollama only computes vectors and keeps nothing. The vault folder is never written to.

**Safe, the index is kept:** restarting, updating or recreating the container; moving the vault (change `VAULT_PATH`); restarting or updating Ollama; changing the answer model.

**What deletes or replaces index data:**

| Action | What happens |
| --- | --- |
| Deleting the app data folder or `fmv.db` | Everything is gone and indexing starts over |
| A publication changes in a new vault release | After **Re-read index.csv**, that publication's text and vectors are rebuilt on the next run; everything else is kept |
| `index.csv` no longer lists some publications | Their index rows are removed. If the drop is large (more than 5% or 25 publications), nothing is removed until you confirm on the Index page, in case the vault folder or `index.csv` is wrong |
| **Rebuild meaning search** on the Index page | Deletes all stored vectors so they can be rebuilt with a new model; page text and keyword search are kept. It takes two clicks |
| Stopping or interrupting a run | Only the publication in progress is discarded |

**Changing the embedding model is guarded.** The database records which model and version built its vectors. If `EMBED_MODEL` no longer matches, or Ollama has a different version of the model, meaning search switches off and the Index page explains why, but nothing is deleted. Setting `EMBED_MODEL` back turns it on again. Only **Rebuild meaning search** deletes the old vectors.

**Back it up.** Include `APPDATA_PATH` in your backups once the meaning pass is done; it represents hours of GPU time. Stop the container first (most backup tools do this for you) so the copy is consistent, or copy `fmv.db` together with `fmv.db-wal` and `fmv.db-shm`.

## Security

The app is read-only toward your vault and has no user accounts or uploads. What matters is who can reach it. Pick one of these, from simplest to most involved:

1. **Home network only (default).** Leave `FMV_PASSWORD` empty and don't forward the port on your router. Anyone on your LAN can use it; nobody outside can reach it.
2. **Private remote access with a VPN.** Keep option 1 and reach your network from outside with [Tailscale](https://tailscale.com) or WireGuard. Nothing is exposed to the internet, and there's nothing extra to configure in the app.
3. **Built-in password.** Set `FMV_PASSWORD` to a long passphrase. Everyone must then sign in, except devices on `TRUSTED_NETWORKS` (for example `192.168.1.0/24`) that connect directly. Requests relayed by a reverse proxy or tunnel are never treated as trusted, whatever address they come from. Failed sign-ins are slowed and limited per address, and sessions last `SESSION_DAYS`. If you expose the app to the internet this way, put HTTPS in front of it (a reverse proxy such as Caddy, Nginx Proxy Manager or Traefik, or a Cloudflare Tunnel), because a password sent over plain HTTP can be read in transit.
4. **Your own sign-in layer.** If you already run Authelia, Authentik, Cloudflare Access or a reverse proxy with its own login, leave `FMV_PASSWORD` empty and let that layer decide who gets in. Make sure the app's port is only reachable through the proxy.

With a password set, only `TRUSTED_NETWORKS` can start or stop indexing; signed-in visitors can search, read, download and, if `REMOTE_ASK=true`, ask up to `ASK_PER_MINUTE` questions a minute.

Other protections are always on. The container runs as an unprivileged user with no Linux capabilities and a read-only filesystem, writing only to its data folder. The vault is mounted read-only. API actions require a custom request header that other websites cannot send, and pages carry `nosniff`, `same-origin` referrer and same-origin framing headers.

## Updating

- **The app:** `docker compose pull && docker compose up -d`. The index is kept.
- **A new vault release:** copy it over the old one (unchanged zips are byte-identical), then on the Index page press **Re-read index.csv** and **Index the whole vault**. Only new or changed publications are processed, using the SHA-256 hashes in `index.csv`.
- **Moving the vault:** change `VAULT_PATH` and restart. Nothing needs re-indexing.

## Settings

All settings live in `.env`; [`.env.example`](.env.example) documents each one. Resource caps come from `CPU_LIMIT` and `MEM_LIMIT` in `.env`; `cpu_shares` (low priority under contention) is in [`docker-compose.yml`](docker-compose.yml).

## How it works

- **Storage:** one SQLite database holds the catalog from `index.csv`, the citation map, page text with an FTS5 keyword index, and int8 vectors in [sqlite-vec](https://github.com/asg017/sqlite-vec).
- **Search:** keyword (BM25) and vector results are merged with Reciprocal Rank Fusion at the page level, then grouped by publication.
- **Page text:** extracted from each PDF's text layer with [pypdfium2](https://github.com/pypdfium2-team/pypdfium2). The Markdown edition has no page markers, so the PDFs are the source of page numbers.
- **Files:** PDFs and EPUBs are stored uncompressed inside the vault zips, so they are served straight from the zip with HTTP range requests and nothing is extracted.
- **Readers:** [PDF.js](https://mozilla.github.io/pdf.js/) for PDF, [foliate-js](https://github.com/johnfactotum/foliate-js) for EPUB, [marked](https://marked.js.org) for Markdown, all bundled so the app works offline.

Code layout: `app/` is the FastAPI back end (`catalog.py`, `vaultfs.py`, `indexer.py`, `search.py`, `main.py`); `static/` is the front end, plain HTML, CSS and JavaScript with no build step.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt uvicorn
python tools/make_test_vault.py "/path/to/T.Rex Arms Field Manual Vault" ./testvault --per-family 3
uvicorn tools.fake_ollama:app --port 11434 &          # optional stand-in for Ollama
VAULT_DIR=./testvault DATA_DIR=./data OLLAMA_URL=http://127.0.0.1:11434 uvicorn app.main:app --reload --port 18473
```

`tools/fmv_survey.sh` reports a vault's layout and consistency (zip compression, `index.csv` paths, Markdown statistics) and saves a few sample publications.

## Support

If this saves you time, you can support its development on [Ko-fi](https://ko-fi.com/theinkedtail). Bug reports and ideas are welcome as [issues](https://github.com/Rangermike96/field-manual-vault-explorer/issues).

## License

MIT; see [LICENSE](LICENSE). Bundled third-party files keep their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

The publications in the vault are U.S. Government works. The collection, conversions, index and citation map are the work of T.REX ARMS and are not included here.
