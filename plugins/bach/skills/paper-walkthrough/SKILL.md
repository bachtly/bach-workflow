---
name: paper-walkthrough
description: Turn a list of research papers (arXiv links, DOIs, PDFs) into a guided reading walkthrough artifact — the paper's own verbatim passages shown in context with the key sentence boxed, a plain-language note on what it means and its role in the paper, Back/Next stepping, overview and jargon list. Use when the user gives papers and asks to "walk me through", "help me read", "guide me through these papers", or make a reading walkthrough.
---

# Paper walkthrough

An evidence-first reading aid for someone who reads slowly and rarely reads papers. Every step shows a **verbatim** passage from the paper, checked against the source text. The AI only points at it and explains it.

## Files (`<skill_dir>` is this skill's folder)
- `scripts/workflow.js`: Workflow script. Parallel Opus readers (one per paper) fetch the full text, pick 10–16 passages, write `data/<n>.json` and verify the quotes. Then a Sonnet agent builds the page and publishes it.
- `scripts/extract_figures.py <arxiv id|html|pdf> --out <dir> --n <k>`: downloads every figure (arXiv HTML first, subfigures and SVG supported, code listings kept as text) and parses every HTML table, writing `<dir>/site/figures/<k>/*` and a manifest `<dir>/data/figures_<k>.json` (label, kind, caption, image/table, order, section, follows). Empty HTML items and PDF-only papers are cropped from the PDF with PyMuPDF at 2x. Every SVG also gets a PNG preview (`<name>.preview.png`, PyMuPDF 2x; PDF crop if that fails), recorded as `preview`/`previews` in the manifest, because Read cannot display SVG. Decision: the page keeps the SVG; the PNG is for the reader agent to view only and is not published.
- `scripts/verify_quotes.py <raw.txt> <paper.json> [--write]`: checks each quote and its context, and each figure/table caption (the "Figure k:" prefix is ignored), against the raw text, and reports figure steps with an image that lack `"viewed": true`. Exits 1 on any failure or unviewed figure; steps without a caption are only reported.
- `scripts/build_page.py <data_dir> <out.html> <count>`: embeds the JSON into `assets/template.html` (placeholders `__DATA__` and `__MISSING__`), copies referenced images next to `index.html`, and prints the list of files to publish as JSON on its last line.
- `assets/example-paper.json`: a FICTIONAL paper showing the data shape and the detailed note style (4-7 sentences; line breaks and "- " bullets render safely). Readers must never copy from it. The data shape for one paper. Steps have `"kind": "text"` (default), `"figure"` or `"table"`. Figure and table steps carry `label`, verbatim `caption`, `image` (or `images`, or code `text`) or `table: {header, rows}`, `viewed` (true once the image was viewed with Read), `note`, and an optional `highlight` (table: `[[row, col], ...]`; figure: `{x, y, w, h}` in 0-1 fractions, only after the reader viewed the image). Text steps may carry `refs: ["Figure 2"]`, shown as jump links.

## Steps
1. Gather the paper list: a name and URL for each, or a local PDF path. Output folder: `./paper-walkthrough/<YYYY-MM-DD>-<topic-slug>/` under the project root, as an absolute path. Don't overwrite an existing walkthrough folder unless the user asks to update it.
2. Run the workflow in the background:
   `Workflow({ scriptPath: "<skill_dir>/scripts/workflow.js", args: { dir, title: "Paper walkthrough: <topic>", skill: "<skill_dir>", papers: [{name, url}, ...] } })`
   To add papers to an existing walkthrough, pass the full list plus `slug` and `base_version` from get_artifact.
3. When it finishes, give the user:
   - the artifact URL
   - a table per paper: source (full text, preprint or abstract only), text step count, figures and tables included, verified count (quotes and captions)
   - caveats

## Known caveats
- Publisher papers (Springer, Elsevier and others) are often paywalled. The reader then uses an open preprint or falls back to the abstract. Never invent full-text content. Offer to redo a paper if the user provides the PDF.
- arXiv HTML drops inline maths (τ², pass^k), so quotes can show gaps. `source_note` says this, and the notes use the correct terms.
- Figures need PyMuPDF only for the PDF path (`pip install pymupdf`); the arXiv HTML path is stdlib only. Figures of paywalled or abstract-only papers are not available. Cropped PDF figures can be imperfect, so the reader views every image and re-crops bad ones.
- The Back/Next bar is a sticky bar at the top of the reading pane (no bottom copy); Next/Back scroll back to it. Keys: arrows and j/k.
- The page publishes `index.html` plus every figure file (publish_files with a files list).
- The scripts need Python 3. Paper fetching uses whatever the reader agent has: curl, WebFetch, pypdf or pdftotext.
