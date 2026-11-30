---
name: web-research
description: Deep, iterative web research on a given topic, with a PRISMA-style evidence trail in CSV files. Paraphrases the topic with industry terms, then streams every query and URL through parallel cheap agents (Haiku search+screen, Haiku fetch+verbatim harvest), with batched low-effort Opus judging that expands on key terms over multiple rounds until coverage saturates. Use whenever the user asks to "research", "deep dive", "investigate", "find everything about", "survey the landscape of", compare options, find solutions or best practices, or wants a thorough, well-sourced understanding of a topic, even if they don't say "web research".
---

# Web Research

A streaming expand-and-read loop. It is fast because it runs cheap agents in parallel and batches Opus judging, and it leaves evidence on disk at every step.

**Invoking this skill opts into a large fan-out.** One Workflow can start 20–100+ agents per round, which is above the default workflow size guideline. Concurrency is capped by the runtime at min(16, CPUs−2).

## Architecture

| Step | Who | Shape | Writes |
|---|---|---|---|
| 0 Frame | main loop (you), low effort | once | `frame.json` → `init_run.py` → run folder |
| 1 Search + screen | Haiku · low (`bach:research-search`) | 1 agent per query, streaming | `search/<qid>.json` |
| — Dedupe + cap | workflow script (no model) | in-memory, race-free | — |
| 2 Fetch + harvest | `fetch.py --batch` (curl) → WebFetch fallback; Haiku · low harvests verbatim (`bach:research-page`) | 1 agent per batch of up to 5 of a query's URLs, streaming | `pages/`, `fetch/`, `notes/<sid>.json`, `notes/<sid>.struct.json` |
| — Recall check | `record.py` (L1 script terms vs L2 Haiku terms) | per page | `_recall` in the note |
| 2b Re-harvest | Sonnet · low | only pages with recall < 0.5 | overwrites the note |
| 3 Judge | Opus · low | 1 batch per round, once all notes are in (the only barrier) | `judge/<r>-final.json` |
| 3c Interim snapshot | main loop (you) via `CronCreate` | deeper/deepest only: every 5 min, delta only (`digest.py`) | `snapshots/interim.md`, same HTML artifact URL |
| 4 Report | main loop (you) | once | `report.md`, HTML artifact (replaces interim, if any) |

Every agent runs `record.py` after writing its JSON. That rebuilds **all CSVs** under a file lock, so the CSVs are always current and can be used mid-run.

## Prerequisite (blocker)

`pdftotext` (poppler) must be installed. `init_run.py` refuses to start without it, because PDFs (papers, reports, standards) would otherwise be lost or read lossily through WebFetch.
- If it prints `BLOCKED`, ask the user to run `! brew install poppler` (Linux: `apt install poppler-utils`), then retry.
- Pass `--allow-no-pdf` only if the user explicitly accepts losing every PDF source, and state that in the report's Method section.

## Inputs (ask only what is unclear, in one AskUserQuestion)

- **topic**
- **purpose/audience**: market scan, technical, academic, decision
- **recency need**: e.g. last 12 months, or none
- **depth**: standard / deeper / deepest (default standard)
- **outcome types**, one or more from `references/outcome-types.json`:

| Type | Answers |
|---|---|
| `solutions` | How do people solve X? |
| `landscape` | Who/what is in space X? |
| `comparison` | A vs B vs C? |
| `situation` | What is happening with X? |
| `root_cause` | Why does X fail? |
| `how_to` | Steps to do X? |
| `best_practices` | What is recommended for X? |

Infer the types from the wording when it is obvious ("how do teams handle…" → solutions + best_practices).

## Budgets (`scripts/init_run.py`)

| | standard | deeper | deepest |
|---|---|---|---|
| paraphrases (round 1 queries) | 3 | 5 | 10 |
| results screened / query | 8 | 10 | 10 |
| URLs fetched / query | 3 | 5 | 5 |
| new terms queued / round | 3 | 5 | 8 |
| queries / later round | 5 | 8 | 12 |
| **fetch cap (hard)** | 30 | 100 | 250 |
| max rounds (safety) | 3 | 6 | 10 |

The fetch cap is the real limit, and there are no minimum rounds. To override a budget, add `"budget": {...}` to `frame.json`.

### Page batches and context fit

One page agent harvests up to `batch_pages` (default 5) of one query's screened-in URLs, in rank order, so the base context (~15k tokens with the lean agent, ~35k without) and its cache write are paid once per batch instead of once per page. `fetch.py --batch` fetches them in parallel in one call and takes pages in order while their text fits `batch_chars` (default 150k chars, about 40k tokens). The first page with content always goes in. The agent then shows them all in one reply with `fetch.py --show <sid> <k>`, in parts under 20KB each, because Claude Code moves a Bash result over about 25KB to a file and shows only a 2KB preview. A page that needs the WebFetch fallback reserves 30k chars. The rest are listed as `deferred`. The workflow puts them first in that query's next batch, where `fetch.py` reuses the copy on disk. So every batch harvests at least one page, and every URL is harvested once or logged as failed. The agent writes and checks one note per reply, so a bad page does not lose the others. Turns: fetch, show, one per page, return (5 pages: 8 turns, against 15 for one agent per page). A crashed agent loses only its first page; the rest are retried in the next batch.

Worst case for one agent, at about 3.75 chars per token:

| Part | Tokens |
|---|---|
| base context (system prompt, tools, this task) | ~15k with the lean `research-page` agent, ~36k without |
| page text: `batch_chars` 150k chars | ~40k |
| notes it writes (measured: a note is about 0.8x its page) | ~32-40k |
| **total** | **~90-115k**, under Haiku's 200k window |

Each page is already capped at `page_chars` (60k) when it is fetched, so the default budget always holds at least two full pages. A first page bigger than `batch_chars` (only if you set `batch_chars` below `page_chars`) goes in on its own.

### Prompt layout

Every agent prompt in `workflow.js` is a static part, then `=== THIS TASK ===`, then that agent's values (query, qid, sids, URLs, round, earlier queries). The static part uses only run-level values (topic, paths, `types_spec`, budget), so it is byte-identical for every agent of one kind in a run. `scripts/test_prompt_prefix.mjs` checks this. Keep new per-agent values below the marker.

## Procedure

### 0. Frame (you, low effort, no web calls)

1. Paraphrase the topic N ways (N from the budget table). Mix: industry jargon, layman wording, acronym and its expanded form, an adjacent-field term, problem framing ("how to X"), and one non-English or regional term if relevant. Add the recency need into the wording where it matters, using the real current year, never a hardcoded one.
2. Write `frame.json` to the scratchpad:
   `{"topic","purpose","recency","depth","types":[...],"paraphrases":[...]}`
3. Run `python3 <skill_dir>/scripts/init_run.py <frame.json>` from the project root. It creates `./research/<YYYY-MM-DD>-<slug>/` and prints the Workflow args JSON.
4. Tell the user the run folder path. They can open the CSVs at any time.

### 1–3. Run the workflow

Call `Workflow` with `scriptPath: <skill_dir>/workflow.js` and `args: <the printed JSON object>`. Pass it as a JSON object, not a string.

The script loops over rounds on its own: search+screen → dedupe/cap → fetch+harvest (+ Sonnet re-harvest) → judge → stop check → next round. Don't poll its status; you are notified when it finishes. The 5-min snapshot cron (3c, deeper/deepest only) reads files on disk only. If it is interrupted, relaunch with `resumeFromRunId`.

Stop conditions:

| Who decides | Condition |
|---|---|
| script | **Budget**: fetch cap reached |
| script | **Repetition**: >50% of a later round's results were already seen (counted before dedupe) |
| script | no new queries, no usable pages, or max rounds |
| final judge | **Answered**: every key question has ≥2 independent sources (can stop after round 1) |
| final judge | **Saturation**: <20% new terms, or <3 new facts |
| final judge | **Drift**: most new terms are off-topic |

Expand queries come from the judge: contradictions, important single-source claims, key numbers (to find the original source and date), recency gaps, one-sided sources (limitations/vs queries), and central named entities (their official page).

### 3c. Interim snapshots (you, every 5 min while the workflow runs; deeper/deepest only)

**Skip this step at `standard` depth.** A standard run (fetch cap 30) gets only 1–2 ticks, and each one re-renders and republishes the HTML in the main session, so the snapshots cost more than they show. Just wait for the workflow notification; the user can open the CSVs in the run folder meanwhile.

At `deeper` and `deepest`, right after launching the Workflow, call `CronCreate` with `cron: "*/5 * * * *"`, `recurring: true`, and the prompt `web-research interim snapshot: <run_dir>`. Then run one tick at once, so the user gets the artifact link in the first minutes. The cron only fires while the main loop is idle, which it is while the workflow runs.

Each tick:
1. Run `python3 <skill_dir>/scripts/digest.py <run_dir>`. It prints progress, judge passes, and only the notes not yet digested (up to 8 claims each).
2. Update `<run_dir>/snapshots/interim.md` incrementally. Don't rewrite it from scratch.
   - **Status**: round, pages fetched vs the cap, time.
   - **Emerging answer**: 3–5 lines. What the evidence says so far.
   - **Findings by theme**: cite `[sid]`, with a provisional confidence (same rules as the report). Upgrade it when a second independent source lands.
   - **What changed since the last snapshot**: new themes, claims that now have corroboration, new contradictions.
   - **Gaps and next**: questions still under 2 sources, and the judge's next queue.
3. Render it to `<run_dir>/report.html`, with a visible "INTERIM · not final" banner. Publish with that same `file_path` every tick, so the URL never changes. Load `artifact-design` on the first tick only.
4. Run `digest.py <run_dir> --mark`. It marks only the items that were printed, so notes that arrive mid-tick go into the next one.
5. If `NEW NOTES (0)` and no new judge pass, skip steps 2–4.

Cost: one Opus pass over about 5 minutes of new notes per tick. Never reread the CSVs or raw pages during a tick. If a tick is lost, `digest.py <run_dir> --all` rebuilds from everything.

When the workflow-completion notification arrives, `CronDelete` the job first (if you created one), then go to step 4.

### 4. Report (you)

1. Read `rounds.csv`, `terms.csv`, `analysis_<type>.csv`, and `sources.csv`. Open individual `notes/<sid>.json` only for claims you cite. Don't reread raw pages unless a claim is disputed.
2. Write `report.md` in the run folder:
   1. TL;DR (3–5 lines)
   2. Key concepts / glossary (top terms, 1 line each)
   3. Findings by theme. Each claim is cited `[sid]` → URL and gets a confidence: **high** (≥2 independent sources, at least one primary), **medium** (2 sources, or 1 primary), **low** (single non-primary source)
   4. Analysis tables, aggregated per outcome type (e.g. one row per solution with `src_count`)
   5. Disagreements and open questions
   6. Method: a PRISMA flow table (identified → duplicates → screened out → sought → not retrieved → included), rounds run, stop reason, models used
   7. Sources: sid, title, URL, date, source_type, and flags for undated or low quality
3. Publish the report as an HTML artifact (a PRISMA flow diagram plus sortable analysis tables), following the Artifact tool's rules. Write it to `<run_dir>/report.html`, the same path the interim snapshots used, so it replaces them at the same URL with no banner. If `snapshots/interim.md` exists (deeper/deepest), start from it: its themes and confidence levels are the draft. Verify them against the CSVs.
4. In chat, give a short TL;DR, the run folder path, and the artifact link.

## Rules

- Paraphrase and never paste long passages. Quotes are ≤15 words, at most one per source in the report.
- Never invent citations. Every cited claim must trace to a `notes/<sid>.json` entry.
- Flag low-quality, vendor-only, and undated sources.
- Never edit the CSVs by hand. They are rebuilt from the JSON files by `record.py`.
- PDFs are never sent to WebFetch. A PDF that `pdftotext` can't read (scanned, or download failed) is logged as failed in `sources.csv`.
- HTML: boilerplate (nav, popups, and header/footer/aside outside `<main>`/`<article>`) is stripped. If stripping would remove more than 50% of the text, the full text is kept instead (`html_mode=raw`). Pages over 60k characters (`budget.page_chars`) are cut on a paragraph boundary, keeping the start plus whole tables from the cut part, with a visible `[TRUNCATED: ...]` marker (`truncated=yes`, `full_chars` in `fetch/<sid>.json`).
- Don't reread URLs. The workflow dedupes on normalised URLs across all rounds.
- If the workflow reports `dropped_by_cap > 0`, say so in the Method section. Truncation must never be silent.

## Files

| Path | Purpose |
|---|---|
| `workflow.js` | Orchestration (rounds, streaming pipeline, judge, stop logic) and all agent prompts (static part first, per-agent values last) |
| `../../agents/research-search.md`, `../../agents/research-page.md` | Lean worker agent types: short system prompt, only the tools each step needs, no MCP tools, no CLAUDE.md. If the plugin wasn't reloaded and they are missing, `workflow.js` logs it and falls back to the default agent |
| `scripts/test_prompt_prefix.mjs` | Runs `workflow.js` with stub agents and checks each prompt kind shares one static prefix: `node scripts/test_prompt_prefix.mjs` |
| `scripts/init_run.py` | Frame → run folder, `run.json`, `args.json`, budgets, outcome-type spec text |
| `scripts/fetch.py` | curl + HTML→markdown (stdlib only), PDF via `pdftotext`, bot-wall/JS-only detection, L1 terms, `--from-file` for the WebFetch fallback, `--print` puts the L1 terms and page on stdout so the page agent needs one call, `--batch` fetches up to 5 pages, keeps those within the `batch_chars` budget and lists the rest as deferred, `--show <sid> <k>` prints part k of a kept page. Exit 0 ok · 3 → WebFetch fallback · 4 hard fail, no fallback (PDFs) |
| `scripts/structural_terms.py` | L1 terms: headings, bold, code, acronyms, capitalised n-grams |
| `scripts/digest.py` | Interim snapshots: prints progress plus notes/judge passes not yet digested; `--mark` commits them; `--all` replays everything |
| `scripts/record.py` | Rebuilds every CSV from the JSON files (file-locked); `--check` validates an item and computes harvest recall; on bad JSON it prints the parse error and the text near it, so one retry fixes it |
| `references/outcome-types.json` | Columns and harvest hints per outcome type |

Run folder: `run.json`, `args.json`, `queries.csv`, `sources.csv`, `terms.csv`, `rounds.csv`, `analysis_<type>.csv`, `search/`, `pages/`, `fetch/`, `notes/`, `judge/`, `snapshots/` (`interim.md`, `state.json`; deeper/deepest only), `report.md`, `report.html`.
