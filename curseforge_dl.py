#!/usr/bin/env python3
"""
CurseForge Downloader — standalone CLI (no bot, no account).

Downloads CurseForge mod files (e.g. The Sims 4) directly from the real CDN.
Cloudflare protection is bypassed with scrapling.StealthyFetcher (patchright).

Why this exists
--------------
CurseForge pages do not expose a direct download link. The public page only
contains an ``/install/<fileId>`` reference; the actual file lives behind a
redirect on ``edge.forgecdn.net``. This tool resolves that chain:

    1. fetch mod page        -> fileId from /install/<fid>
    2. api/v1/mods/<pid>/files/<fid>/download
                              -> 307 redirect to edge.forgecdn.net CDN
       (pid can be any valid project; CF only validates fileId)
    3. stream download from CDN, validate zip magic bytes (PK\\x03\\x04)

Usage
-----
    python curseforge_dl.py URL [URL ...] [-o OUTDIR] [--max N]
    cat links.txt | python curseforge_dl.py -i -

Exit code is non-zero if any download fails (useful in scripts/CI).
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import time
from typing import Optional
from urllib.parse import unquote

from scrapling import StealthyFetcher
from curl_cffi import requests as cr

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("curseforge-dl")

# CF api/v1 only validates fileId; any valid project id works as fallback.
_FALLBACK_PID = "1194006"
_CDN_API = "https://www.curseforge.com/api/v1/mods/{pid}/files/{fid}/download"
_CHUNK = 1024 * 1024
_KB = 1024
_MB = 1024 * 1024
_URL_RE = re.compile(r"curseforge\.com/([^/]+)/([^/]+)/([^/?#]+)")


def _fmt(n: int) -> str:
    if n >= _MB:
        return f"{n / _MB:.1f} MB"
    if n >= _KB:
        return f"{n // _KB} KB"
    return f"{n} B"


def _fetch_html(url: str) -> str:
    resp = StealthyFetcher.fetch(url, headless=True, stealthy_headers=True)
    if resp.status != 200:
        raise RuntimeError(f"fetch mod page failed: HTTP {resp.status}")
    return (getattr(resp, "body", b"") or b"").decode("utf-8", "replace")


def _file_id(html: str) -> int:
    m = re.search(r"/install/(\d+)", html)
    if not m:
        raise RuntimeError("fileId not found (page structure may have changed)")
    return int(m.group(1))


def _mod_name(html: str, slug: str) -> str:
    m = re.search(r"<title>([^<|]+)", html)
    if m:
        return (m.group(1).split("|")[0].strip() or slug)
    return slug


def _cdn_location(fid: int, timeout: int = 30) -> tuple[str, int]:
    """Return (cdn_url, content_length) via api/v1 + HEAD for real size."""
    api = _CDN_API.format(pid=_FALLBACK_PID, fid=fid)
    r = cr.get(api, impersonate="chrome", allow_redirects=False, timeout=timeout)
    if r.status_code not in (301, 302, 303, 307):
        raise RuntimeError(f"api/v1 failed: HTTP {r.status_code} (not a redirect)")
    cdn = r.headers.get("location")
    if not cdn:
        raise RuntimeError("api/v1 returned no CDN location")
    size = 0
    try:
        h = cr.head(cdn, impersonate="chrome", timeout=timeout, allow_redirects=True)
        size = int(h.headers.get("content-length", 0) or 0)
    except Exception:
        size = 0
    return cdn, size


def _filename(cdn: str, fallback: str) -> str:
    fn = unquote(cdn.split("/")[-1].split("?")[0]) or f"{fallback}.zip"
    if not fn.lower().endswith((".zip", ".package", ".rar")):
        fn = f"{fallback}.zip"
    return fn


def _progress(done: int, total: int, tty: bool) -> None:
    if not tty:
        return  # keep logs clean when piped / redirected
    if total:
        pct = done * 100 // total
        bar = "#" * (pct // 5)
        line = f"\r  [{pct:3d}% {bar:<20}] {_fmt(done)}/{_fmt(total)}"
    else:
        line = f"\r  {_fmt(done)}"
    sys.stderr.write(line)
    sys.stderr.flush()


def download(url: str, outdir: str) -> dict:
    """Download one URL to outdir. Returns a result dict (never raises)."""
    tty = sys.stderr.isatty()
    t0 = time.time()
    try:
        mod = _URL_RE.search(url)
        if not mod:
            return {"url": url, "ok": False, "err": "not a valid CurseForge mod URL"}
        game, cat, slug = mod.groups()
        base = f"https://www.curseforge.com/{game}/{cat}/{slug}"

        html = _fetch_html(base)
        fid = _file_id(html)
        name = _mod_name(html, slug)

        cdn, size = _cdn_location(fid)
        fname = _filename(cdn, name)
        out = os.path.join(outdir, fname)

        r = cr.get(cdn, impersonate="chrome", timeout=600, stream=True)
        if r.status_code != 200:
            raise RuntimeError(f"CDN failed: HTTP {r.status_code}")

        got = 0
        with open(out, "wb") as f:
            for chunk in r.iter_content(_CHUNK):
                if not chunk:
                    continue
                f.write(chunk)
                got += len(chunk)
                _progress(got, size, tty)
        if tty:
            sys.stderr.write("\n")

        # VALIDATE: must be a real archive, not an HTML interstitial.
        with open(out, "rb") as f:
            magic = f.read(2)
        if magic != b"PK":
            os.remove(out)
            return {"url": url, "ok": False,
                    "err": f"not a valid file (magic {magic!r}); got HTML interstitial"}

        return {"url": url, "ok": True, "file": out, "name": name,
                "size": got, "dur": time.time() - t0}
    except Exception as e:
        return {"url": url, "ok": False, "err": str(e)[:200]}


def _collect(args) -> list[str]:
    urls: list[str] = list(args.urls)
    if args.input:
        src = sys.stdin if args.input == "-" else open(args.input, encoding="utf-8")
        with src:
            for line in src:
                line = line.strip()
                if line and "curseforge.com" in line:
                    urls.append(line)
    return urls


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="curseforge_dl",
        description="Download CurseForge mod files via the real CDN (standalone).")
    ap.add_argument("urls", nargs="*", help="CurseForge mod URLs")
    ap.add_argument("-i", "--input", help="read URLs from file ('-' for stdin), one per line")
    ap.add_argument("-o", "--out", default="downloads", help="output directory (default: downloads)")
    ap.add_argument("--max", type=int, default=0, help="max downloads (0 = all)")
    ap.add_argument("--version", action="version", version="curseforge-dl 1.0.0")
    args = ap.parse_args(argv)

    urls = _collect(args)
    if not urls:
        ap.error("no URLs provided (positional args or -i)")

    os.makedirs(args.out, exist_ok=True)
    if args.max:
        urls = urls[: args.max]

    log.info("CurseForge Downloader — %d link(s), out=%s", len(urls), args.out)
    ok = 0
    for i, u in enumerate(urls, 1):
        log.info("[%d/%d] %s", i, len(urls), u)
        res = download(u, args.out)
        if res["ok"]:
            ok += 1
            log.info("  ✅ %s — %s (%.1fs)", res["name"], _fmt(res["size"]), res["dur"])
        else:
            log.error("  ❌ failed: %s", res["err"])

    log.info("\nDone: %d/%d succeeded -> %s", ok, len(urls), os.path.abspath(args.out))
    return 0 if ok == len(urls) else 1


if __name__ == "__main__":
    sys.exit(main())
