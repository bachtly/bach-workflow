// Smoke test for workflow.js with stubbed agents: one judge call per round, no interim pass, and page
// agents run per batch of a query's URLs, with deferred pages retried in the next batch.
// Run: node plugins/bach/skills/web-research/scripts/test_workflow.mjs
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import assert from 'node:assert/strict'

const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'workflow.js'), 'utf8')
  .replace(/^export const meta/m, 'const meta')
const AsyncFunction = (async () => {}).constructor
const run = new AsyncFunction('args', 'agent', 'pipeline', 'log', src)

// pipeline(items, ...stages): each stage gets (prev result, item); items run concurrently
const pipeline = (items, ...stages) => Promise.all(items.map(async (it) => {
  let r = it
  for (const s of stages) r = await s(r, it)
  return r
}))

const calls = []
let n = 0
const deferredOnce = new Set()
const agent = async (prompt, opts) => {
  calls.push({ prompt, ...opts })
  if (opts.phase === 'Search') {
    return { results: [1, 2, 3, 4].map(rank => ({ rank, url: `https://example.com/${++n}`, include: true })) }
  }
  if (opts.phase === 'Pages') {
    // batch prompt lists its pages as "  <sid> -> <url>"; the first batch of each query defers its last page
    const sids = [...prompt.matchAll(/^  (r\d+q\d+-\d+) -> /gm)].map(m => m[1])
    const deferred = sids.length > 1 && !deferredOnce.has(sids[0].split('-')[0]) ? [sids.at(-1)] : []
    deferredOnce.add(sids[0].split('-')[0])
    return { pages: sids.filter(s => !deferred.includes(s)).map(sid => ({ sid, status: 'ok', recall: 1, l1_terms: 0 })), deferred }
  }
  if (opts.phase === 'Judge') {
    const round = calls.filter(c => c.phase === 'Judge').length
    return { new_terms: 3, new_facts: 5, stop: false, next_queue: [{ query: `next query ${round}`, origin: 'term' }] }
  }
  throw new Error(`unexpected phase ${opts.phase}`)
}

const res = await run({
  run_dir: '/tmp/run', skill_dir: '/tmp/skill', topic: 'test topic', today: '2026-01-01',
  queue: [{ query: 'q1' }, { query: 'q2' }],
  budget: { cap: 100, max_rounds: 3 },
}, agent, pipeline, () => {})

const judges = calls.filter(c => c.phase === 'Judge')
assert.equal(res.rounds.length, 3)
assert.equal(judges.length, res.rounds.length, 'exactly one judge call per round')
for (const j of judges) {
  assert.ok(!/interim|early/i.test(j.label), `unexpected judge label ${j.label}`)
  assert.ok(!/interim/i.test(j.prompt), 'judge prompt still mentions an interim pass')
  assert.match(j.prompt, /judge\/\d+-final\.json/)
}
// the round judge sees every harvested note of its round
assert.equal((judges[0].prompt.match(/notes\/r1q\d+-\d+\.json/g) || []).length, res.rounds[0].included)
// pages: one agent per batch, lean agent type, every picked URL harvested exactly once
const pages = calls.filter(c => c.phase === 'Pages')
for (const p of pages) assert.equal(p.agentType, 'bach:research-page')
const queries = calls.filter(c => c.phase === 'Search').length
assert.equal(pages.length, queries * 2, 'one batch per query plus one for its deferred page')
const harvested = res.rounds.reduce((a, r) => a + r.included, 0)
assert.equal(harvested, queries * 4, 'every picked URL harvested once')
assert.equal(res.fetched, harvested)
console.log(`ok: ${res.rounds.length} rounds, ${judges.length} judge calls, stop: ${res.stop_reason}`)
