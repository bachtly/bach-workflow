#!/usr/bin/env python3
"""Fetch one URL to local markdown (no model), plus L1 structural terms.

Usage:
  fetch.py <run_dir> <sid> <url>               curl-style fetch -> pages/<sid>.md
  fetch.py <run_dir> <sid> <url> --from-file   page was already written by the agent (WebFetch fallback)
  fetch.py <run_dir> --batch <sid> <url> [<sid> <url> ...]   1-5 pages, fetched in parallel. One JSON line
            sorts them into printed / fallback / deferred / failed by the batch char budget. Always exit 0.
  fetch.py <run_dir> --show <sid> <k>          part k of a printed page (L1 terms, then the page text)
  --print   on success, also print the L1 terms and (curl only) the page itself after the JSON line,
            so the page agent harvests from this one call without re-reading the file

Writes pages/<sid>.md, fetch/<sid>.json, notes/<sid>.struct.json, then rebuilds the CSVs.
Prints one JSON line. Exit codes:
  0  page usable
  3  failed, agent should fall back to WebFetch
  4  failed, do NOT fall back (PDFs: WebFetch would hand back a lossy small-model rendition)
"""
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import record  # noqa: E402
import structural_terms  # noqa: E402

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
TIMEOUT = 20
MAX_BYTES = 25_000_000
# Page text handed to the harvest agent. The agent re-reads the page on every turn, so a 165k-char page
# costs ~40k tokens per turn. Override per run with "budget": {"page_chars": N} in frame.json.
MAX_CHARS = 60_000
TABLE_SHARE = 1 / 3  # at most this share of the cap goes to tables salvaged from the cut tail
PDF_MIN_CHARS = 200
INSTALL_HINT = "install poppler for pdftotext: brew install poppler (macOS) / apt install poppler-utils"
MIN_CHARS = 600
# --batch: one page agent harvests up to MAX_BATCH pages. The page text printed per batch is capped at
# BATCH_CHARS (~40k tokens), so the agent's context stays well inside Haiku's window. Override it with
# "budget": {"batch_chars": N} in frame.json. Pages that do not fit are DEFERRED to the next batch.
MAX_BATCH = 5
BATCH_CHARS = 150_000
FALLBACK_CHARS = 30_000  # context reserved for a page the agent must get through WebFetch
# Claude Code moves a Bash result over ~25KB to a file and shows the agent only a 2KB preview, so
# --show prints a page in parts below that.
PART_BYTES = 20_000
BLOCK_MARKERS = (
    "just a moment...", "enable javascript", "checking your browser", "access denied",
    "verify you are human", "captcha", "please turn javascript on", "attention required",
)

# Never content.
HARD_SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "canvas", "select", "button", "nav"}
# Boilerplate only when OUTSIDE <main>/<article> (an article's own <header>/<aside> is content).
SOFT_SKIP = {"header", "footer", "aside", "form"}
SKIP_ROLES = {"navigation", "banner", "contentinfo", "search"}
POPUP_RE = re.compile(r"cookie|consent|gdpr|newsletter-signup|modal-backdrop", re.I)
BLOCK = {"p", "div", "section", "article", "main", "br", "tr", "table", "blockquote", "figure",
         "figcaption", "dl", "dt", "dd", "ul", "ol"}
# If boilerplate stripping removes more than this share of the text, keep the unstripped text instead.
MIN_KEEP_RATIO = 0.5


class MD(HTMLParser):
    """HTML -> markdown. Emits two streams: `out` (boilerplate stripped) and `raw` (only HARD_SKIP removed)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.raw = [], []
        self.hard = 0                         # depth inside HARD_SKIP
        self.soft_tag, self.soft_depth = None, 0  # element currently skipped as boilerplate
        self.content = 0                      # depth inside <main>/<article>
        self.pre = 0
        self.title, self.in_title = "", False

    def emit(self, s):
        self.raw.append(s)
        if not self.soft_tag:
            self.out.append(s)

    def is_boilerplate(self, tag, attrs):
        a = dict(attrs)
        if (a.get("role") or "").lower() in SKIP_ROLES:
            return True
        if POPUP_RE.search((a.get("id") or "") + " " + (a.get("class") or "")):
            return True
        return tag in SOFT_SKIP and not self.content

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        if tag in HARD_SKIP:
            self.hard += 1
            return
        if self.hard:
            return
        if self.soft_tag:
            if tag == self.soft_tag:
                self.soft_depth += 1
        elif self.is_boilerplate(tag, attrs):
            self.soft_tag, self.soft_depth = tag, 1
        if tag in ("main", "article"):
            self.content += 1
        if re.fullmatch(r"h[1-6]", tag):
            self.emit("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.emit("\n- ")
        elif tag in ("strong", "b"):
            self.emit("**")
        elif tag == "code" and not self.pre:
            self.emit("`")
        elif tag == "pre":
            self.pre += 1
            self.emit("\n```\n")
        elif tag in ("td", "th"):
            self.emit(" | ")
        elif tag in BLOCK:
            self.emit("\n\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in HARD_SKIP:
            self.hard = max(0, self.hard - 1)
            return
        if self.hard:
            return
        if re.fullmatch(r"h[1-6]", tag):
            self.emit("\n")
        elif tag in ("strong", "b"):
            self.emit("**")
        elif tag == "code" and not self.pre:
            self.emit("`")
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)
            self.emit("\n```\n")
        elif tag in BLOCK:
            self.emit("\n")
        if tag in ("main", "article"):
            self.content = max(0, self.content - 1)
        if self.soft_tag and tag == self.soft_tag:
            self.soft_depth -= 1
            if self.soft_depth <= 0:
                self.soft_tag = None

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        if self.hard:
            return
        self.emit(data if self.pre else re.sub(r"\s+", " ", data))


def tidy(text):
    text = re.sub(r"\*\*\s*\*\*", "", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def html_to_md(html):
    """Returns (title, markdown, mode). Falls back to the unstripped text when stripping looks too aggressive
    (e.g. an unclosed <header> swallowing the page)."""
    p = MD()
    p.feed(html)
    p.close()
    stripped, raw = tidy("".join(p.out)), tidy("".join(p.raw))
    if raw and len(stripped) < MIN_KEEP_RATIO * len(raw):
        return p.title.strip(), raw, "raw"
    return p.title.strip(), stripped, "stripped"


def download(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip, deflate"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        raw = r.read(MAX_BYTES + 1)
        enc = (r.headers.get("Content-Encoding") or "").lower()
        if enc == "gzip":
            raw = gzip.decompress(raw)
        elif enc == "deflate":
            raw = zlib.decompress(raw)
        ctype = (r.headers.get("Content-Type") or "").lower()
        charset = r.headers.get_content_charset() or "utf-8"
        return raw, ctype, charset, r.status


def is_pdf_url(url):
    return bool(re.search(r"\.pdf($|[?#])", url, re.I))


def pdf_to_text(raw, path):
    tool = shutil.which("pdftotext")
    if not tool:
        return None
    tmp = path + ".pdf"
    with open(tmp, "wb") as f:
        f.write(raw)
    try:
        return subprocess.run([tool, "-layout", tmp, "-"], capture_output=True, text=True, timeout=60).stdout
    finally:
        os.remove(tmp)


def page_cap(run_dir):
    budget = (record.read_json(os.path.join(run_dir, "run.json"), {}) or {}).get("budget") or {}
    try:
        return max(MIN_CHARS, int(budget.get("page_chars") or MAX_CHARS))
    except (TypeError, ValueError):
        return MAX_CHARS


def clean_cut(text, limit):
    """Longest prefix of text within limit that ends on a block boundary (paragraph, then line, then word)."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    for sep in ("\n\n", "\n", " "):
        i = head.rfind(sep)
        if i >= limit * 0.8:
            return head[:i].rstrip()
    return head


def find_tables(text):
    """(start, block) for each markdown table (2+ lines starting with '|'), with the heading above it."""
    tables, heading, rows, start, pos = [], "", [], 0, 0
    for line in text.split("\n") + [""]:
        s = line.strip()
        if s.startswith("|"):
            if not rows:
                start = pos
            rows.append(s)
        else:
            if len(rows) >= 2:
                tables.append((start, (heading + "\n\n" if heading else "") + "\n".join(rows)))
            rows = []
            if s.startswith("#"):
                heading = s
        pos += len(line) + 1
    return tables


def cap_page(text, limit):
    """Returns (text, truncated). Keeps the start of the page, cut on a clean boundary, plus whole tables
    from the cut part while they fit, with visible markers so the harvest knows the page is partial."""
    if len(text) <= limit:
        return text, False
    floor = len(clean_cut(text, int(limit * (1 - TABLE_SHARE))))
    picked, used = [], 0
    for start, t in find_tables(text):
        if start >= floor and used + len(t) + 2 <= limit * TABLE_SHARE:
            picked.append((start, t))
            used += len(t) + 2
    head = clean_cut(text, limit - used)
    tables = [t for start, t in picked if start >= len(head)]
    marker = f"\n\n[TRUNCATED: page cut at {len(head)} of {len(text)} chars"
    if tables:
        marker += f"; {len(tables)} table(s) from the cut part follow"
    out = head + marker + "]\n"
    if tables:
        out += "\n" + "\n\n".join(tables) + "\n\n[END OF TRUNCATED PAGE]\n"
    return out, True


def show_output(sid, text, terms, with_page):
    """--print: put the L1 terms (and the page) on stdout so the agent needs no extra Read/cat turn."""
    print(f"=== L1 terms ({len(terms)}) ===")
    print(" | ".join(t["term"] for t in terms))
    if with_page:
        print(f"=== page pages/{sid}.md ({len(text)} chars) ===")
        print(text)
        print("=== end of page ===")


class Done(Exception):
    def __init__(self, meta, code):
        super().__init__(code)
        self.meta, self.code = meta, code


def finish(run_dir, sid, meta, code):
    """Record the outcome of one fetch (fetch/<sid>.json, plus the L1 terms on success) and stop it."""
    record.write_json(os.path.join(run_dir, "fetch", sid + ".json"), meta)
    if meta["status"] == "ok":
        terms = structural_terms.extract(read_page(run_dir, sid))
        record.write_json(os.path.join(run_dir, "notes", sid + ".struct.json"), {"sid": sid, "terms": terms})
        meta["l1_terms"] = len(terms)
    raise Done(meta, code)


def fetch_one(run_dir, sid, url, from_file=False):
    """Fetch one URL to pages/<sid>.md. Returns (meta, exit code). Does not rebuild the CSVs."""
    try:
        _fetch_one(run_dir, sid, url, from_file)
    except Done as d:
        return d.meta, d.code
    raise AssertionError("unreachable")


def _fetch_one(run_dir, sid, url, from_file):
    for d in ("pages", "fetch", "notes"):
        os.makedirs(os.path.join(run_dir, d), exist_ok=True)
    page = os.path.join(run_dir, "pages", sid + ".md")
    meta = {"sid": sid, "url": url, "method": "webfetch" if from_file else "curl",
            "status": "failed", "reason": "", "bytes": 0, "chars": 0, "title": ""}

    if from_file:
        if not os.path.exists(page):
            meta["reason"] = "page file missing"
            finish(run_dir, sid, meta, 3)
        with open(page, encoding="utf-8", errors="replace") as f:
            text = f.read()
        meta.update(chars=len(text), bytes=len(text.encode()))
        if len(text) < MIN_CHARS // 2:
            meta["reason"] = "webfetch returned too little text"
            finish(run_dir, sid, meta, 3)
        full = len(text)
        text, meta["truncated"] = cap_page(text, page_cap(run_dir))
        if meta["truncated"]:
            with open(page, "w", encoding="utf-8") as f:
                f.write(text)
            meta.update(chars=len(text), full_chars=full)
        meta["status"] = "ok"
        finish(run_dir, sid, meta, 0)

    # A PDF never goes to the WebFetch fallback: fail loudly instead (exit 4).
    pdf_fail = 4 if is_pdf_url(url) else 3
    try:
        raw, ctype, charset, status = download(url)
    except urllib.error.HTTPError as e:
        meta["reason"] = f"http {e.code}"
        finish(run_dir, sid, meta, pdf_fail)
    except Exception as e:  # timeouts, TLS, DNS
        meta["reason"] = type(e).__name__ + ": " + str(e)[:120]
        finish(run_dir, sid, meta, pdf_fail)

    meta["bytes"] = len(raw)
    if len(raw) > MAX_BYTES:
        meta["reason"] = f"too large (> {MAX_BYTES} bytes)"
        finish(run_dir, sid, meta, pdf_fail)

    if "pdf" in ctype or raw[:5] == b"%PDF-" or is_pdf_url(url):
        meta["format"] = "pdf"
        text = pdf_to_text(raw, page)
        if text is None:
            meta["reason"] = "pdftotext missing; " + INSTALL_HINT
            finish(run_dir, sid, meta, 4)
        if len(text.strip()) < PDF_MIN_CHARS:
            meta["reason"] = "pdf has no text layer (scanned?)"
            finish(run_dir, sid, meta, 4)
        title = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:200]
    else:
        if "html" in ctype or "xml" in ctype or not ctype:
            title, text, meta["mode"] = html_to_md(raw.decode(charset, errors="replace"))
        else:
            title, text = "", raw.decode(charset, errors="replace")
        low = text[:3000].lower()
        if len(text) < MIN_CHARS:
            meta["reason"] = f"too little text ({len(text)} chars), likely JS-rendered"
            finish(run_dir, sid, meta, 3)
        if len(text) < 5000 and any(m in low for m in BLOCK_MARKERS):
            meta["reason"] = "bot wall"
            finish(run_dir, sid, meta, 3)

    full = len(text)
    text, meta["truncated"] = cap_page(text, page_cap(run_dir))
    if meta["truncated"]:
        meta["full_chars"] = full
    header = f"# {title}\n\nSource: {url}\n\n" if title else f"Source: {url}\n\n"
    with open(page, "w", encoding="utf-8") as f:
        f.write(header + text)
    meta.update(status="ok", title=title[:200], chars=len(text))
    finish(run_dir, sid, meta, 0)


def read_page(run_dir, sid):
    with open(os.path.join(run_dir, "pages", sid + ".md"), encoding="utf-8", errors="replace") as f:
        return f.read()


def read_terms(run_dir, sid):
    return (record.read_json(os.path.join(run_dir, "notes", sid + ".struct.json"), {}) or {}).get("terms", [])


def batch_budget(run_dir):
    budget = (record.read_json(os.path.join(run_dir, "run.json"), {}) or {}).get("budget") or {}
    try:
        return max(MIN_CHARS, int(budget.get("batch_chars") or BATCH_CHARS))
    except (TypeError, ValueError):
        return BATCH_CHARS


def cached(run_dir, sid, url):
    """A page an earlier batch fetched and then deferred: reuse it instead of downloading it again."""
    meta = record.read_json(os.path.join(run_dir, "fetch", sid + ".json"))
    if (isinstance(meta, dict) and meta.get("status") == "ok" and meta.get("url") == url
            and os.path.exists(os.path.join(run_dir, "pages", sid + ".md"))):
        return meta
    return None


def plan_batch(items, budget):
    """items: [(sid, status, exit code, chars)] in batch order. Returns ({sid: state}, chars used), with
    state printed | fallback | deferred | failed. Pages go in, in order, while they fit the budget. The first
    one with content always goes in, so every batch makes progress. A WebFetch fallback reserves
    FALLBACK_CHARS, because the agent will hold that text in its context too."""
    used, states = 0, {}
    for sid, status, code, chars in items:
        if status == "ok":
            need = chars
        elif code == 3:
            need = FALLBACK_CHARS
        else:
            states[sid] = "failed"
            continue
        if used and used + need > budget:
            states[sid] = "deferred"
            continue
        used += need
        states[sid] = "printed" if status == "ok" else "fallback"
    return states, used


def split_parts(text, limit=PART_BYTES):
    """Split text on line boundaries into parts of at most `limit` UTF-8 bytes (a longer line is cut)."""
    parts, cur, size = [], [], 0
    for line in text.split("\n"):
        while len(line.encode("utf-8")) >= limit:
            n = b = 0
            for ch in line:
                if b + len(ch.encode("utf-8")) > limit - 1:
                    break
                b += len(ch.encode("utf-8"))
                n += 1
            if cur:
                parts.append("\n".join(cur))
                cur, size = [], 0
            parts.append(line[:n])
            line = line[n:]
        b = len(line.encode("utf-8")) + 1
        if cur and size + b > limit:
            parts.append("\n".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += b
    if cur:
        parts.append("\n".join(cur))
    return parts


def page_parts(run_dir, sid):
    """What the agent sees of one page: its L1 terms, then the page text, in parts that each stay under
    the size at which Claude Code moves a Bash result to a file and shows only a 2KB preview."""
    terms, text = read_terms(run_dir, sid), read_page(run_dir, sid)
    full = (f"=== L1 terms ({len(terms)}) ===\n" + " | ".join(t["term"] for t in terms) + "\n"
            f"=== page pages/{sid}.md ({len(text)} chars) ===\n" + text)
    return split_parts(full)


def show_part(run_dir, sid, k):
    parts = page_parts(run_dir, sid)
    if not 1 <= k <= len(parts):
        sys.exit(f"{sid} has parts 1-{len(parts)}")
    print(f"=== {sid} part {k}/{len(parts)} ===")
    print(parts[k - 1])
    print(f"=== end of {sid} part {k}/{len(parts)} ===")
    sys.exit(0)


def run_batch(run_dir, pairs):
    """--batch: fetch up to MAX_BATCH pages in parallel, then say which ones fit the char budget."""
    for d in ("pages", "fetch", "notes"):
        os.makedirs(os.path.join(run_dir, d), exist_ok=True)

    def one(pair):
        sid, url = pair
        meta = cached(run_dir, sid, url)
        return (meta, 0) if meta else fetch_one(run_dir, sid, url)

    with ThreadPoolExecutor(max_workers=len(pairs)) as ex:
        results = list(ex.map(one, pairs))
    items = [(sid, m["status"], code, len(read_page(run_dir, sid)) if m["status"] == "ok" else 0)
             for (sid, _), (m, code) in zip(pairs, results)]
    budget = batch_budget(run_dir)
    states, used = plan_batch(items, budget)
    record.rebuild(run_dir)
    out = {}
    for state in ("printed", "fallback", "deferred", "failed"):
        out[state] = [sid for sid, *_ in items if states[sid] == state]
    out["parts"] = {sid: len(page_parts(run_dir, sid)) for sid in out["printed"]}
    out["reasons"] = {sid: m.get("reason", "") for (sid, *_), (m, _) in zip(items, results) if m["status"] != "ok"}
    out.update(budget_chars=budget, used_chars=used)
    print(json.dumps(out, ensure_ascii=False))
    sys.exit(0)


def main():
    # Windows pipes default to the ANSI code page; page text is arbitrary Unicode.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = sys.argv[1:]
    if len(args) == 4 and args[1] == "--show" and args[3].isdigit():
        show_part(args[0], args[2], int(args[3]))
    if len(args) >= 2 and args[1] == "--batch":
        pairs = list(zip(args[2::2], args[3::2]))
        if len(args) % 2 or not 1 <= len(pairs) <= MAX_BATCH:
            sys.exit(f"usage: fetch.py <run_dir> --batch <sid> <url> [<sid> <url> ...] (1-{MAX_BATCH} pages)")
        run_batch(args[0], pairs)
    from_file = "--from-file" in args
    show = "--print" in args
    args = [a for a in args if a not in ("--from-file", "--print")]
    if len(args) != 3:
        sys.exit("usage: fetch.py <run_dir> <sid> <url> [--from-file] [--print]")
    run_dir, sid, url = args
    meta, code = fetch_one(run_dir, sid, url, from_file)
    record.rebuild(run_dir)
    print(json.dumps(meta))
    if show and meta["status"] == "ok":
        # after --from-file the agent wrote this text itself, so it already has it: print only the L1 terms
        show_output(sid, read_page(run_dir, sid), read_terms(run_dir, sid), not from_file)
    sys.exit(code)


if __name__ == "__main__":
    main()
