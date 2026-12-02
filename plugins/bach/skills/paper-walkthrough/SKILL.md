---
name: paper-walkthrough
description: Turn a list of research papers (arXiv links, DOIs, PDFs) into a guided reading walkthrough artifact — the paper's own verbatim passages shown in context with the key sentence boxed, a plain-language note on what it means and its role in the paper, Back/Next stepping, overview and jargon list. Use when the user gives papers and asks to "walk me through", "help me read", "guide me through these papers", or make a reading walkthrough.
---

# Paper walkthrough

An evidence-first reading aid for someone who reads slowly and rarely reads papers. Every step shows a **verbatim** passage from the paper, checked against the source text. The AI only points at it and explains it.

## Files (`<skill_dir>` is this skill's folder)
- `scripts/workflow.js`: Workflow script. Parallel Opus readers (one per paper) fetch the full text, pick 10–16 passages, write `data/<n>.json` and verify the quotes. Then a Sonnet agent builds the page and publishes it.
- `scripts/verify_quotes.py <raw.txt> <paper.json> [--write]`: checks each quote and its context against the raw text. Exits 1 on any failure.
- `scripts/build_page.py <data_dir> <out.html> <count>`: embeds the JSON into `assets/template.html` (placeholders `__DATA__` and `__MISSING__`).
- `assets/example-paper.json`: the data shape for one paper.

## Steps
1. Gather the paper list: a name and URL for each, or a local PDF path. Output folder: `./paper-walkthrough/<YYYY-MM-DD>-<topic-slug>/` under the project root, as an absolute path. Don't overwrite an existing walkthrough folder unless the user asks to update it.
2. Run the workflow in the background:
   `Workflow({ scriptPath: "<skill_dir>/scripts/workflow.js", args: { dir, title: "Paper walkthrough: <topic>", skill: "<skill_dir>", papers: [{name, url}, ...] } })`
   To add papers to an existing walkthrough, pass the full list plus `slug` and `base_version` from get_artifact.
3. When it finishes, give the user:
   - the artifact URL
   - a table per paper: source (full text, preprint or abstract only), step count, verified count
   - caveats

## Known caveats
- Publisher papers (Springer, Elsevier and others) are often paywalled. The reader then uses an open preprint or falls back to the abstract. Never invent full-text content. Offer to redo a paper if the user provides the PDF.
- arXiv HTML drops inline maths (τ², pass^k), so quotes can show gaps. `source_note` says this, and the notes use the correct terms.
- The scripts need Python 3 (stdlib only). Paper fetching uses whatever the reader agent has: curl, WebFetch, pypdf or pdftotext.
