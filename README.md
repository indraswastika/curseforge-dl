# CurseForge Downloader

A standalone command-line tool to download CurseForge mod files (e.g. *The Sims 4*)
directly from the CDN — no browser, no account, no manual clicking.

---

## Key techniques

This is not a simple `requests.get`. CurseForge actively protects its files, so
the tool uses a specific chain (verified end-to-end):

- **Cloudflare bypass** — the mod page is fetched with
  [`scrapling.StealthyFetcher`](https://github.com/D4Vinci/Scrapling) (backed by
  patchright/Playwright). It impersonates a real browser with stealth headers, so
  CurseForge's bot protection is bypassed without a logged-in session.
- **CDN redirect resolution** — the public page only exposes an `/install/<fileId>`
  reference; the actual file lives behind
  `api/v1/mods/<pid>/files/<fid>/download`, which returns a `307` redirect to
  `edge.forgecdn.net/...`. The project id is irrelevant (CurseForge only validates
  the fileId), so a fixed fallback pid is used.
- **Streamed download** — [`curl_cffi`](https://github.com/lexiforest/curl-cffi)
  issues a browser-impersonated `GET` on the CDN URL and streams the body in 1 MB
  chunks. Large mods (200 MB+) are written straight to disk and never buffered
  fully in RAM.
- **Archive validation** — before reporting success, the first two bytes are checked
  for the `PK` magic. This catches the classic trap where CurseForge returns an HTML
  interstitial instead of a zip, which would otherwise produce a "corrupted" file.

---

## Features

- Download a **single mod** or **many mods** in one run.
- Read URLs from a **file or stdin** (`-i links.txt`) — one URL per line.
- **Progress bar** on a terminal; clean, single-line logs when piped.
- **Validates every download** — rejects HTML interstitials, not just any `200`.
- **Script-friendly** — exits non-zero if any download fails (works in CI).
- **Pure Python**, no external service or API key required.

---

## Install

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium       # scrapling / patchright backend
```

Requirements: Python 3.10+, `scrapling`, `curl-cffi`.

---

## Usage

```bash
# Single mod
python curseforge_dl.py "https://www.curseforge.com/sims4/create-a-sim/nana7-daisy-bottom-for-teen"

# Several links at once
python curseforge_dl.py URL1 URL2 URL3 -o ~/mods

# From a file (one URL per line)
cat links.txt | python curseforge_dl.py -i -

# Limit how many to process
python curseforge_dl.py -i links.txt --max 20
```

### Options

| Flag | Default | Description |
|------|---------|-------------|
| `urls` | – | One or more CurseForge mod URLs |
| `-i, --input` | – | Read URLs from a file (`-` for stdin), one per line |
| `-o, --out` | `downloads` | Output directory |
| `--max` | `0` (all) | Maximum number of downloads to process |

---

## Limitations

- Respect each mod's license and CurseForge's Terms of Service.
- Bot protection can change at any time; if a fetch starts failing, the
  `scrapling` backend is the first thing to bump.

---

## License

MIT — use it, break it, improve it.
