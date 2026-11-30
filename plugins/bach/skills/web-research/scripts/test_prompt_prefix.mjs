// Runs workflow.js with stubbed agents and checks the prompt layout for prompt caching: for each kind of agent,
// the text before "=== THIS TASK ===" is byte-identical across agents and holds no per-agent value.
// Search and page agents go through worker() (lean bach:research-* agent types); both are covered.
// Run: node scripts/test_prompt_prefix.mjs
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'

const src = readFileSync(fileURLToPath(new URL('../workflow.js', import.meta.url)), 'utf8')
  .replace('export const meta', 'const meta')
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
const run = new AsyncFunction('args', 'agent', 'pipeline', 'log', src)

const MARK = '\n\n=== THIS TASK ===\n'
const calls = []
let judged = 0
async function agent(prompt, opts) {
  calls.push({ prompt, opts })
  const tail = prompt.split(MARK)[1] || ''
  if (opts.phase === 'Search') {
    const qid = tail.match(/search\/(r\d+q\d+)\.json/)[1]
    const n = qid === 'r1q02' ? 1 : 3   // batches of different sizes
    return { results: Array.from({ length: n }, (_, i) => ({ rank: i + 1, url: `https://ex${qid}.org/p${i + 1}`, include: true })) }
  }
  if (opts.label.startsWith('pages')) {
    const sids = [...tail.matchAll(/^ {2}(\S+) -> /gm)].map(m => m[1])
    return { pages: sids.map((sid, i) => ({ sid, status: 'ok', method: 'curl', recall: i === 1 ? 0.2 : 0.9, l1_terms: 10, missing: ['Foo Bar'] })), deferred: [] }
  }
  if (opts.label.startsWith('reharvest')) return { status: 'ok', method: 'reharvest', recall: 0.8, l1_terms: 10, missing: [] }
  judged++
  return { new_terms: 3, new_facts: 5, next_queue: [{ query: `term query ${judged}`, origin: 'term' }, { query: `expand query ${judged}`, origin: 'expand' }], stop: judged > 2, stop_reason: 'saturation' }
}
async function pipeline(items, ...stages) {
  return Promise.all(items.map(async (it, i) => {
    let r = it
    for (let k = 0; k < stages.length; k++) r = await stages[k](k ? r : it, it, i)
    return r
  }))
}

const args = {
  run_dir: 'C:\\runs\\r1', skill_dir: 'C:\\skill', topic: 'Topic X', purpose: 'P', recency: 'none', today: '2026-11-30',
  types: ['landscape'], types_spec: '- type "landscape": spec', budget: { per_query: 3 },
  queue: [{ query: 'alpha one' }, { query: 'beta two' }, { query: 'gamma three' }, { query: 'delta four' }],
}
await run(args, agent, pipeline, () => {})

const kind = c => c.opts.phase === 'Judge' ? 'judge' : c.opts.label.split(' ')[0]
const byKind = {}
for (const c of calls) (byKind[kind(c)] ||= []).push(c.prompt)
for (const k of ['search', 'pages', 'reharvest', 'judge']) assert.ok((byKind[k] || []).length >= 2, `need 2+ ${k} prompts, got ${(byKind[k] || []).length}`)

// Values that differ per agent: none may appear before the marker.
const dynamic = [/r\d+q\d+/, /https:\/\/ex/, /alpha one|beta two|gamma three|delta four|term query|expand query/, /Foo Bar/,
  /for round \d|round: \d|"round":\d/,/\d+ pages\b/, /-final\.json/, /\binterim\b|\bEARLY\b/]
for (const [k, prompts] of Object.entries(byKind)) {
  const prefixes = prompts.map(p => {
    assert.equal(p.split(MARK).length, 2, `${k}: prompt must have exactly one THIS TASK marker`)
    return p.split(MARK)[0]
  })
  const tails = new Set(prompts.map(p => p.split(MARK)[1]))
  assert.equal(tails.size, prompts.length, `${k}: tails should differ, or the test is not testing anything`)
  for (const p of prefixes) assert.equal(p, prefixes[0], `${k}: static prefix differs between agents`)
  for (const re of dynamic) assert.ok(!re.test(prefixes[0]), `${k}: per-agent value ${re} leaked into the static prefix`)
  assert.ok(prefixes[0].includes('Topic X'), `${k}: run context belongs in the prefix`)
  console.log(`ok ${k}: ${prompts.length} prompts share a ${prefixes[0].length}-char prefix`)
}
const judgeTails = byKind.judge.map(p => p.split(MARK)[1])
assert.ok(judgeTails.some(t => t.includes('round: 2')) && judgeTails.some(t => t.includes('round: 1')), 'judge prompts should span rounds')
// one judge per round, no interim pass
assert.equal(byKind.judge.length, new Set(judgeTails.map(t => t.match(/round: (\d+)/)[1])).size, 'one judge call per round')
// worker() spawns: search and page agents use the lean agent types, the others the default agent
const types = { search: 'bach:research-search', pages: 'bach:research-page', reharvest: undefined, judge: undefined }
for (const c of calls) assert.equal(c.opts.agentType, types[kind(c)], `${kind(c)}: agentType ${c.opts.agentType}`)
console.log('all ok')
