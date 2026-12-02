"""Extract every figure and table of a paper (arXiv HTML first, PDF as fallback).

Usage:
  python extract_figures.py <src> --out <dir> [--n 1] [--base <url>] [--mode html|pdf]
    <src>  arXiv id (2406.13352), arXiv/any URL, local .html file (give --base) or local/remote .pdf
Writes:
  <dir>/site/figures/<n>/*.png|svg|jpg   images (paths in the manifest are relative to <dir>/site)
  <dir>/data/figures_<n>.json            manifest, items in document order:
    {"label","kind":"figure|table","caption","image"|"images"|"table":{"header","rows"},
     "order":0..1 position in the text, "section","follows": text just before it, "source":"html|pdf"}
HTML path: LaTeXML <figure class="ltx_figure|ltx_table">; <img>/<object> images are downloaded relative to the
page URL, <table class="ltx_tabular"> is parsed into header/rows (colspan/rowspan repeated).
PDF path: PyMuPDF (pip install pymupdf). Finds "Figure k"/"Table k" caption blocks, clips the region
between caption and the nearest body-text block, tightens it to images/drawings/text and renders at 2x.
Every SVG also gets a PNG preview (<name>.preview.png, PyMuPDF, 2x) because the Read tool cannot display SVG;
the manifest item records it as "preview" (or "previews", parallel to "images"). If SVG rendering fails, the
preview is the PDF crop of the same figure ("preview_source": "pdf"). The page keeps the SVG (sharp, zoomable);
previews are for viewing only and are not published. Reader: view the preview, not the SVG.
Prints a summary; warnings go to stderr. Exit 0 even with warnings.
"""
import argparse, json, os, re, sys, urllib.request, urllib.parse
from html.parser import HTMLParser

UA = {"User-Agent": "paper-walkthrough/1.0 (research reading aid)"}
VOID = {"img", "br", "hr", "meta", "link", "input", "source", "col", "area", "base", "wbr"}
LABEL_RE = re.compile(r"^\s*(Figure|Fig\.|Table)\s+([A-Z]?\.?\d+[A-Za-z]?)\s*[:.|]?\s*", re.I)

def warn(*a): print("WARN", *a, file=sys.stderr)

def fetch(url, binary=True):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read()
        return data, r.geturl(), r.headers.get("Content-Type", "")

# ---------------------------------------------------------------- HTML ----
class Node:
    __slots__ = ("tag", "attrs", "kids", "text", "start", "parent", "sec")
    def __init__(s, tag, attrs, parent, start):
        s.tag, s.attrs, s.kids, s.text, s.start, s.parent, s.sec = tag, dict(attrs), [], "", start, parent, ""
    def cls(s): return (s.attrs.get("class") or "").split()

class Tree(HTMLParser):
    def __init__(s):
        super().__init__(convert_charrefs=True)
        s.root = Node("root", [], None, 0); s.cur = s.root
        s.ann = False; s.buf = []; s.n = 0; s.figs = []; s.section = ""; s.in_head = None
    def handle_starttag(s, tag, attrs):
        nd = Node(tag, attrs, s.cur, s.n); nd.sec = s.section
        s.cur.kids.append(nd)
        if tag in ("figure",): s.figs.append(nd)
        if re.fullmatch(r"h[1-6]", tag): s.in_head = nd
        if tag in ("annotation", "annotation-xml"): s.ann = True
        if tag not in VOID: s.cur = nd
    def handle_startendtag(s, tag, attrs):
        s.handle_starttag(tag, attrs)
        if tag not in VOID: s.handle_endtag(tag)
    def handle_endtag(s, tag):
        if tag in VOID: return
        n = s.cur
        while n is not None and n.tag != tag: n = n.parent
        if n is None or n.parent is None: return
        if tag in ("annotation", "annotation-xml"): s.ann = False
        if s.in_head is n:
            t = re.sub(r"\s+", " ", text_of(n)).strip()
            if t: s.section = t
            s.in_head = None
        s.cur = n.parent
    def handle_data(s, d):
        s.cur.kids.append(d)
        if not s.ann: s.buf.append(d); s.n += len(d)

def text_of(n, skip=None):
    """Plain text of a node; math -> alttext; skips nodes in `skip` and the caption tag spans."""
    if isinstance(n, str): return n
    if skip and n in skip: return ""
    if n.tag in ("annotation", "annotation-xml"): return ""
    if n.tag == "math":
        t = "".join(text_of(k) for k in n.kids)  # presentation MathML text (annotation = LaTeX is skipped)
        return t if t.strip() else n.attrs.get("alttext", "")
    if n.tag in ("script", "style"): return ""
    if n.tag == "br": return " "
    return "".join(text_of(k, skip) for k in n.kids)

BLOCK = {"div", "p", "pre", "li", "tr"}
def text_block(n, skip=None, out=None):
    """Text keeping line breaks (code listings): block elements and ltx_listingline end a line."""
    top = out is None
    out = [] if top else out
    if isinstance(n, str): out.append(n)
    elif skip and n in skip: pass
    elif n.tag == "math": out.append(text_of(n))
    elif n.tag in ("script", "style", "figcaption"): pass
    elif n.tag == "br": out.append("\n")
    else:
        for k in n.kids: text_block(k, skip, out)
        if n.tag in BLOCK or "ltx_listingline" in n.cls(): out.append("\n")
    if top:
        lines = [l.rstrip() for l in "".join(out).replace("\xa0", " ").split("\n")]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")

def walk(n):
    for k in n.kids:
        if isinstance(k, Node):
            yield k
            yield from walk(k)

def clean(s): return re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()

def nested_items(fig, item_set):
    return [f for f in walk(fig) if f in item_set]

def table_to_json(tbl):
    rows_nodes = [r for r in walk(tbl) if r.tag == "tr"]
    # keep only rows of this table, not of a nested table inside a cell
    rows_nodes = [r for r in rows_nodes if nearest(r, "table") is tbl]
    grid, pend, header_n, in_thead = [], {}, None, set()
    for th in [x for x in walk(tbl) if x.tag == "thead" and nearest(x, "table") is tbl]:
        in_thead.update(r for r in walk(th) if r.tag == "tr")
    for ri, tr in enumerate(rows_nodes):
        row, ci = [], 0
        cells = [c for c in tr.kids if isinstance(c, Node) and c.tag in ("td", "th")]
        def fill():
            nonlocal ci
            while (ri, ci) in pend:
                row.append(pend.pop((ri, ci))); ci += 1
        fill()
        for c in cells:
            fill()
            txt = clean(text_of(c))
            cs = int(re.sub(r"\D", "", c.attrs.get("colspan", "1")) or 1)
            rs = int(re.sub(r"\D", "", c.attrs.get("rowspan", "1")) or 1)
            for j in range(cs):
                row.append(txt if j == 0 or True else "")
                for r2 in range(1, rs): pend[(ri + r2, ci)] = txt
                ci += 1
        fill()
        grid.append(row)
    if not grid: return None
    w = max(len(r) for r in grid)
    grid = [r + [""] * (w - len(r)) for r in grid]
    # header rows: <thead>, else rows before the first row whose cells all carry a top rule (booktabs midrule)
    hn = sum(1 for r in rows_nodes if r in in_thead)
    if not hn:
        hn = 1
        for ri, tr in enumerate(rows_nodes):
            if ri == 0: continue
            cells = [c for c in tr.kids if isinstance(c, Node) and c.tag in ("td", "th")]
            if cells and all({"ltx_border_t", "ltx_border_tt"} & set(c.cls()) for c in cells):
                hn = ri; break
        else:
            hn = 1
    hn = min(hn, max(1, len(grid) - 1)) if len(grid) > 1 else 0
    return {"header": grid[:hn], "rows": grid[hn:]}

def nearest(n, tag):
    p = n.parent
    while p is not None and p.tag != tag: p = p.parent
    return p

def extract_html(html, base, outdir, n):
    t = Tree(); t.feed(html)
    allbuf = "".join(t.buf); total = max(1, len(allbuf))
    figs = [f for f in t.figs if {"ltx_figure", "ltx_table"} & set(f.cls())]
    def own_caption(f):
        for k in f.kids:
            if isinstance(k, Node) and k.tag == "figcaption": return k
    capd = {f: own_caption(f) for f in figs}
    items_f = []
    for f in figs:
        cap = capd[f]
        lab = None
        if cap is not None:
            tag = next((x for x in walk(cap) if "ltx_tag" in x.cls()), None)
            tt = clean(text_of(tag)) if tag else clean(text_of(cap))[:30]
            m = LABEL_RE.match(tt + " ")
            if m: lab = ("Table " if m.group(1).lower().startswith("t") else "Figure ") + m.group(2)
        anc = f.parent; has_cap_anc = False
        while anc is not None:
            if anc in capd and capd[anc] is not None: has_cap_anc = True
            anc = anc.parent
        if lab: items_f.append((f, lab))
        elif not has_cap_anc and any(x.tag in ("img", "object", "svg") for x in walk(f)):
            items_f.append((f, None))
    item_set = {f for f, _ in items_f}
    # uncaptioned wrappers around captioned items (subfigure panels holding a figure and a table) are not items
    items_f = [(f, l) for f, l in items_f if l or not nested_items(f, item_set)]
    item_set = {f for f, _ in items_f}
    out, unl = [], 0
    imgdir = os.path.join(outdir, "site", "figures", str(n)); os.makedirs(imgdir, exist_ok=True)
    for f, lab in items_f:
        cap = capd[f]
        kind = "table" if (lab or "").startswith("Table") else "figure"
        if lab is None:
            unl += 1; lab = f"Unlabeled figure {unl}"; warn("figure without caption:", f.attrs.get("id"))
        sub_items = [x for x in nested_items(f, item_set)]
        def owned(x):  # x belongs to f and not to a separately captioned nested item
            return not any(s in nested_chain(x, f) for s in sub_items)
        def nested_chain(x, top):
            p = x.parent; ch = []
            while p is not None and p is not top: ch.append(p); p = p.parent
            return ch
        caption, subs = "", []
        if cap is not None:
            skip = set()
            for x in walk(cap):
                if "ltx_tag" in x.cls(): skip.add(x)
            caption = clean(text_of(cap, skip))
        for sf in walk(f):
            if sf.tag == "figcaption" and sf is not cap and owned(sf):
                subs.append(clean(text_of(sf)))
        # images
        imgs = []
        for x in walk(f):
            if not owned(x): continue
            src = None
            if x.tag == "img": src = x.attrs.get("src")
            elif x.tag == "object" and "svg" in (x.attrs.get("type") or "") or (x.tag == "object" and (x.attrs.get("data") or "").endswith((".svg", ".png", ".jpg"))):
                src = x.attrs.get("data")
            if src and not src.startswith("data:"): imgs.append(src)
            elif src: warn(lab, "data: URI image skipped")
        item = {"label": lab, "kind": kind, "caption": caption, "source": "html",
                "order": round(f.start / total, 5), "section": f.sec,
                "follows": clean("".join(t.buf)[max(0, f.start - 240):f.start])[-160:]}
        if subs: item["subcaptions"] = subs
        slug = ("fig" if kind == "figure" else "tab") + re.sub(r"[^0-9A-Za-z]", "", lab.split(" ", 1)[1] if " " in lab else lab)
        saved = []
        for i, src in enumerate(dict.fromkeys(imgs)):
            url = urllib.parse.urljoin(base, src)
            try:
                data, final, ctype = fetch(url)
            except Exception as e:
                warn(lab, "download failed", url, e); continue
            ext = os.path.splitext(urllib.parse.urlparse(final).path)[1].lower()
            if ext not in (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"):
                ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/svg+xml": ".svg", "image/gif": ".gif", "image/webp": ".webp"}.get(ctype.split(";")[0], ".png")
            name = slug + (f"_{i+1}" if len(set(imgs)) > 1 else "") + ext
            open(os.path.join(imgdir, name), "wb").write(data)
            saved.append(f"figures/{n}/{name}")
        tbls = [x for x in walk(f) if x.tag == "table" and owned(x) and nearest(x, "table") is None or (x.tag == "table" and owned(x) and nearest(x, "table") is not None and nearest(x, "table") not in walk(f))]
        tbls = [x for x in walk(f) if x.tag == "table" and owned(x)]
        tbls = [x for x in tbls if not any(p is not x and p in tbls for p in anc_chain(x))]
        if kind == "table" and tbls and not saved:
            tj = table_to_json(tbls[0])
            if tj: item["table"] = tj
        if saved:
            item["image"] = saved[0]
            if len(saved) > 1: item["images"] = saved
        if "image" not in item and "table" not in item:
            body = text_block(f)  # code listings / verbatim figures: keep the text
            if body.strip():
                item["text"] = body
        if "image" not in item and "table" not in item and "text" not in item:
            warn(lab, "no image or table extracted")
        out.append(item)
    return out

def anc_chain(x):
    p = x.parent
    while p is not None:
        yield p; p = p.parent

# ----------------------------------------------------------------- PDF ----
def extract_pdf(pdf_path, outdir, n, only=None):
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            sys.exit("PyMuPDF missing: pip install pymupdf")
    doc = fitz.open(pdf_path)
    imgdir = os.path.join(outdir, "site", "figures", str(n)); os.makedirs(imgdir, exist_ok=True)
    cap_start = re.compile(r"^\s*(Figure|Fig\.|Table)\s+(\d+|[A-Z]\.\d+)\s*[:.|]", re.I)
    out, seen = [], set()
    from collections import Counter
    cnt = Counter()
    for pg in doc:
        for b in pg.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                for sp in l["spans"]: cnt[round(sp["size"], 1)] += len(sp["text"].strip())
    body_sz = cnt.most_common(1)[0][0] if cnt else 10
    mono = re.compile(r"mono|courier|typewriter|cmtt|consol", re.I)
    for pno, page in enumerate(doc):
        pw, ph = page.rect.width, page.rect.height
        blocks = []
        for b in page.get_text("dict")["blocks"]:
            if b["type"] != 0: continue
            sizes = [s["size"] for l in b["lines"] for s in l["spans"] if s["text"].strip()]
            txt = " ".join("".join(s["text"] for s in l["spans"]).strip() for l in b["lines"]).strip()
            if not txt: continue
            bw = max(1.0, b["bbox"][2] - b["bbox"][0])
            lws = sorted((l["bbox"][2] - l["bbox"][0]) / bw for l in b["lines"])
            blocks.append({"r": fitz.Rect(b["bbox"]), "t": txt, "fill": lws[len(lws) // 2] if len(lws) > 1 else 0, "sz": sum(sizes) / len(sizes) if sizes else 0,
                           "font": b["lines"][0]["spans"][0]["font"] if b["lines"] and b["lines"][0]["spans"] else ""})
        blocks.sort(key=lambda b: (b["r"].y0, b["r"].x0))
        caps = []
        for i, b in enumerate(blocks):
            m = cap_start.match(b["t"])
            if not m: continue
            text, rect, j = b["t"], fitz.Rect(b["r"]), i + 1
            # merge directly following lines of the same caption (same font, tight gap, same column)
            for c in blocks:
                if c is b or c["r"].y0 < rect.y1 - 1: continue
                break
            while j < len(blocks):
                c = blocks[j]
                if (cap_start.match(c["t"]) or abs(c["sz"] - b["sz"]) > 0.3 or c["font"] != b["font"]
                        or c["r"].y0 - rect.y1 > 1.5 or abs(c["r"].x0 - b["r"].x0) > 3 or c["r"].x0 > b["r"].x1 or c["r"].x1 < b["r"].x0): break
                text += " " + c["t"]; rect |= c["r"]; j += 1
            caps.append({"label": ("Table " if m.group(1).lower().startswith("t") else "Figure ") + m.group(2),
                         "text": text, "rect": rect, "sz": b["sz"], "blk": b, "m": m})
        cap_rects = [c["rect"] for c in caps]
        cap_blocks = set(id(c["blk"]) for c in caps)
        try: draws = [d["rect"] for d in page.get_drawings() if d["rect"].width > 0 or d["rect"].height > 0]
        except Exception: draws = []
        imgs = []
        try: imgs = [fitz.Rect(i["bbox"]) for i in page.get_image_info()]
        except Exception: pass
        for c in caps:
            lab = c["label"]
            if lab in seen or (only is not None and lab not in only): continue  # first occurrence wins; later ones are usually in-text mentions
            r, sz = c["rect"], c["sz"]
            colw = r.width
            full = colw > 0.6 * pw
            def body_block(b):
                if id(b) in cap_blocks or b["r"] in cap_rects: return False
                if len(b["t"]) < 100 or b["sz"] < body_sz - 0.4 or mono.search(b["font"]): return False
                if b["fill"] < 0.85: return False  # paragraph lines are justified; table rows are ragged
                return True
            def other_cap(b): return any(b["r"].intersects(x) and x != r for x in cap_rects)
            above = [b for b in blocks if b["r"].y1 <= r.y0 + 1 and (body_block(b) or other_cap(b))]
            below = [b for b in blocks if b["r"].y0 >= r.y1 - 1 and (body_block(b) or other_cap(b))]
            def col_ok(b): return full or (b["r"].x1 > r.x0 and b["r"].x0 < r.x1)
            above = [b for b in above if col_ok(b)]; below = [b for b in below if col_ok(b)]
            top_lim = max([b["r"].y1 for b in above], default=0)
            bot_lim = min([b["r"].y0 for b in below], default=ph)
            is_tab = lab.startswith("Table")
            regs = []
            region_above = fitz.Rect(0, top_lim, pw, r.y0)
            region_below = fitz.Rect(0, r.y1, pw, bot_lim)
            regs = [region_below, region_above] if is_tab else [region_above, region_below]
            clip = None; follows = ""
            for reg in regs:
                reg = fitz.Rect(max(0, r.x0 - 4) if not full else 0, reg.y0, min(pw, r.x1 + 4) if not full else pw, reg.y1)
                if reg.height < 25: continue
                parts = [i for i in imgs if i.intersects(reg)] + [d for d in draws if d.intersects(reg) and d.width < pw * 0.98]
                parts += [b["r"] for b in blocks if b["r"].intersects(reg) and id(b) not in cap_blocks and not other_cap(b)]
                if not parts: continue
                u = fitz.Rect(parts[0])
                for p in parts[1:]: u |= p
                u = fitz.Rect(max(u.x0, reg.x0) - 4, max(u.y0, reg.y0) - 4, min(u.x1, reg.x1) + 4, min(u.y1, reg.y1) + 4)
                if u.height < 20 or u.width < 20: continue
                clip = u; break
            if clip is None:
                warn(lab, f"page {pno+1}: could not locate region"); continue
            seen.add(lab)
            kind = "table" if lab.startswith("Table") else "figure"
            slug = ("fig" if kind == "figure" else "tab") + lab.split(" ", 1)[1].replace(".", "")
            name = slug + ".png"
            page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=clip).save(os.path.join(imgdir, name))
            capt = LABEL_RE.sub("", re.sub(r"-\s+(?=[a-z])", "", c["text"]), count=1).strip()
            ab = max(above, key=lambda b: b["r"].y1, default=None)
            out.append({"label": lab, "kind": kind, "caption": capt, "image": f"figures/{n}/{name}", "source": "pdf",
                        "order": round((pno + clip.y0 / ph) / len(doc), 5), "page": pno + 1,
                        "follows": (ab["t"][-160:] if ab else "")})
    return out

# ---------------------------------------------------------------- main ----
def make_previews(items, out, n, pdf_getter):
    """PNG preview for every SVG image of every item; fall back to a PDF crop of the figure."""
    need_pdf = []
    for it in items:
        imgs = it.get("images") or ([it["image"]] if it.get("image") else [])
        if not any(i.lower().endswith(".svg") for i in imgs): continue
        prev, ok = [], True
        for im in imgs:
            if not im.lower().endswith(".svg"): prev.append(im); continue
            dst = os.path.splitext(im)[0] + ".preview.png"
            try:
                import pymupdf as fz
            except ImportError:
                import fitz as fz
            try:
                doc = fz.open(os.path.join(out, "site", im))
                pm = doc[0].get_pixmap(matrix=fz.Matrix(2, 2), alpha=False)
                pm.save(os.path.join(out, "site", dst)); prev.append(dst)
            except Exception as e:
                warn(it["label"], "SVG preview failed:", e); ok = False; break
        if ok:
            it["preview"] = prev[0]
            if len(prev) > 1: it["previews"] = prev
        else: need_pdf.append(it)
    if need_pdf:
        try:
            pp = pdf_getter()
            got = {g["label"]: g for g in extract_pdf(pp, out, n, only={i["label"] for i in need_pdf})}
            for it in need_pdf:
                g = got.get(it["label"])
                if g: it["preview"] = g["image"]; it["preview_source"] = "pdf"
                else: warn(it["label"], "no preview could be made")
        except Exception as e:
            warn("PDF preview fallback failed:", e)

def main():
    try: sys.stdout.reconfigure(errors="replace")
    except Exception: pass
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("--out", required=True); ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--base"); ap.add_argument("--mode", choices=["html", "pdf"])
    a = ap.parse_args()
    out = os.path.abspath(a.out); os.makedirs(os.path.join(out, "data"), exist_ok=True)
    src, mode = a.src, a.mode
    aid = re.fullmatch(r"(?:arxiv:)?(\d{4}\.\d{4,5}(?:v\d+)?|[a-z\-]+/\d{7})", src, re.I)
    m = re.search(r"arxiv\.org/(?:abs|html|pdf)/([^?#]+?)(?:\.pdf)?$", src)
    if aid or m:
        i = aid.group(1) if aid else m.group(1)
        if mode == "pdf" or (not mode and m and "/pdf/" in src): src = f"https://arxiv.org/pdf/{i}"; mode = "pdf"
        else: src = f"https://arxiv.org/html/{i}"; mode = mode or "html"
    if not mode: mode = "pdf" if src.lower().split("?")[0].endswith(".pdf") else "html"
    items = []
    if mode == "html":
        try:
            if os.path.exists(src):
                html, base = open(src, encoding="utf-8", errors="replace").read(), a.base or src
            else:
                data, base, _ = fetch(src); html = data.decode("utf-8", "replace")
            if "ltx_" not in html: raise RuntimeError("not a LaTeXML page")
            items = extract_html(html, a.base or base, out, a.n)
        except Exception as e:
            warn("HTML path failed:", e)
            if not os.path.exists(src) and "arxiv.org/html/" in src:
                src = src.replace("/html/", "/pdf/"); mode = "pdf"
    if mode == "pdf" and not items:
        if src.startswith("http"):
            data, _, _ = fetch(src); p = os.path.join(out, f"paper_{a.n}.pdf"); open(p, "wb").write(data)
        else: p = src
        items = extract_pdf(p, out, a.n)
    # HTML items that came out empty (e.g. LaTeXML dropped a code listing): crop them from the PDF instead
    empty = {i["label"] for i in items if not (i.get("image") or i.get("table") or i.get("text"))}
    if empty and mode == "html":
        try:
            pid = re.search(r"arxiv\.org/html/([^?#/]+)", src)
            pid = re.sub(r"v\d+$", "", pid.group(1)) if pid else None
            if pid:
                data, _, _ = fetch("https://arxiv.org/pdf/" + pid)
                pp = os.path.join(out, f"paper_{a.n}.pdf"); open(pp, "wb").write(data)
                got = {i["label"]: i for i in extract_pdf(pp, out, a.n, only=empty)}
                for it in items:
                    g = got.get(it["label"])
                    if g and it["label"] in empty: it["image"] = g["image"]; it["image_source"] = "pdf"
                print("filled from PDF:", sorted(got))
        except Exception as e:
            warn("PDF fill failed:", e)
    items.sort(key=lambda x: x["order"])
    def pdf_getter():
        pid = re.search(r"arxiv\.org/(?:html|pdf|abs)/([^?#/]+?)(?:\.pdf)?$", src)
        if mode == "pdf" and os.path.exists(os.path.join(out, f"paper_{a.n}.pdf")): return os.path.join(out, f"paper_{a.n}.pdf")
        if not pid: raise RuntimeError("no PDF source known")
        data, _, _ = fetch("https://arxiv.org/pdf/" + re.sub(r"v\d+$", "", pid.group(1)))
        pp = os.path.join(out, f"paper_{a.n}.pdf"); open(pp, "wb").write(data); return pp
    make_previews(items, out, a.n, pdf_getter)
    man = os.path.join(out, "data", f"figures_{a.n}.json")
    json.dump({"paper": a.n, "mode": mode, "items": items}, open(man, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    nf = sum(i["kind"] == "figure" for i in items); nt = len(items) - nf
    print(f"{mode}: {nf} figures, {nt} tables -> {man}")
    for i in items:
        what = ("text %d chars" % len(i["text"])) if "text" in i else ("table %dx%d" % (len(i["table"]["rows"]), len(i["table"]["rows"][0]) if i["table"]["rows"] else 0)) if "table" in i else ", ".join(i.get("images") or [i.get("image", "NONE")])
        if i.get("preview"): what += " [preview " + i["preview"] + "]"
        print(f"  {i['label']:<12} {i['order']:.3f} {what} | {i['caption'][:60]}")

if __name__ == "__main__":
    main()
