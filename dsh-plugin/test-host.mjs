/**
 * Host-half smoke test: load `index.js` with the running DSH's own
 * `@deepseek-ai/dsh-tools`, register the tools on a fake context, and drive
 * both tools through the real `codegraph` CLI.
 *
 * Run with Electron-as-Node so the ASAR-installed DSH packages resolve:
 *   $env:ELECTRON_RUN_AS_NODE = '1'
 *   & $env:DSH_NODE_EXECUTABLE dsh-plugin/test-host.mjs
 * Optional env:
 *   CODEGRAPH_CLI   path to the codegraph executable (defaults to the repo venv, else `codegraph`)
 *
 * The `why` assertions run against a tiny git repository built in %TEMP% and
 * indexed by the CLI under test, so the test does not depend on this
 * repository's own source layout or on a pre-existing `.codegraph/graph.db`.
 */

import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const repoRoot = resolve(here, '..')
const venvCli = join(repoRoot, '.venv', 'Scripts', 'codegraph.exe')
const cliPath = process.env.CODEGRAPH_CLI || (existsSync(venvCli) ? venvCli : 'codegraph')

let failures = 0
function check(condition, label, detail) {
  if (condition) {
    console.log(`  ok   ${label}`)
  } else {
    failures += 1
    console.error(`  FAIL ${label}${detail === undefined ? '' : ` — ${detail}`}`)
  }
}

// Prefer the workspace copy; when it has no node_modules (this repo keeps the
// plugin source dependency-free), fall back to the copy pnpm installed into the
// running DSH profile, which is the artifact DSH actually loads.
let entry = join(here, 'index.js')
let mod
try {
  mod = await import(pathToFileURL(entry).href)
} catch (error) {
  const installed = join(process.env.DSH_PROFILE_DIR ?? '', 'node_modules', 'dsh-codegraph', 'index.js')
  if (!process.env.DSH_PROFILE_DIR || !existsSync(installed)) throw error
  entry = installed
  mod = await import(pathToFileURL(entry).href)
}
console.log('testing:', entry)
console.log('exports:', Object.keys(mod).join(', '))
check(typeof mod.apply === 'function', 'exports apply')
check(mod.name === 'codegraph', 'exports name')
check(Array.isArray(mod.inject) && ['tools', 'systemPrompt', 'workingDirectory'].every(k => mod.inject.includes(k)),
  'inject lists tools, systemPrompt, workingDirectory', JSON.stringify(mod.inject))
check(typeof mod.Config?.['~standard']?.validate === 'function', 'Config is a Standard Schema (schemastery 3.19+)')

const defaults = mod.Config['~standard'].validate(undefined)
check(defaults.value?.cliPath === 'codegraph' && defaults.value?.timeoutMs === 120000,
  'Config defaults apply', JSON.stringify(defaults.value))
const bad = mod.Config['~standard'].validate({ timeoutMs: 'soon' })
check(Array.isArray(bad.issues) && bad.issues.length > 0, 'Config rejects a non-numeric timeoutMs')

// --- fake host context ------------------------------------------------------

const registered = new Map()
const sections = []
const cleanups = []
const ctx = {
  tools: {
    register(tool) {
      if (registered.has(tool.name)) throw new Error(`duplicate tool ${tool.name}`)
      registered.set(tool.name, tool)
      return () => registered.delete(tool.name)
    },
  },
  systemPrompt: {
    section(section) {
      sections.push(section)
      return () => {}
    },
  },
  workingDirectory: {
    async ensure(agent) {
      return agent.cwd
    },
  },
  effect(fn, label) {
    const dispose = fn()
    if (typeof dispose === 'function') cleanups.push({ dispose, label })
    return dispose
  },
}

mod.apply(ctx, mod.Config['~standard'].validate({ cliPath, timeoutMs: 120000 }).value)

check(registered.size === 2, 'registers exactly two tools', [...registered.keys()].join(', '))
check(registered.has('codegraph_why') && registered.has('codegraph_index'), 'registers codegraph_why and codegraph_index')
check(sections.length === 1 && sections[0].name === 'codegraph:why-hint' && sections[0].order === 2200,
  'registers the why-hint prompt section at order 2200', JSON.stringify(sections.map(s => [s.name, s.order])))
check(sections[0]?.text?.includes('codegraph_why') && sections[0]?.text?.includes('found:false'),
  'prompt section names the tool and the honest no-record answer')
check(cleanups.length === 3, 'tool and prompt registrations are owned by ctx.effect', String(cleanups.length))

const why = registered.get('codegraph_why')
const index = registered.get('codegraph_index')

// DSH's defineTool compiled the parameter spec into JSON Schema.
check(why?.parameters?.type === 'object' && why.parameters.required?.includes('location'), 'why parameters compile with required location')
check(index?.parameters?.type === 'object' && index.parameters.required?.includes('root'), 'index parameters compile with required root')
check(why?.output?.schema?.type === 'object' && typeof why.output.render === 'function', 'why declares output schema and renderer')
check(typeof why?.presentCall === 'function' && why.presentCall({ location: 'a.py:1' })?.title === 'Why this line exists', 'presentCall produces a generic read card')
check(why?.isConcurrencySafe === undefined || why.isConcurrencySafe({}) === false, 'why is not marked concurrency-safe (conservative default)')

const signal = () => new AbortController().signal
const lines = []
const tempDirs = []
function tempDir(prefix) {
  const dir = mkdtempSync(join(tmpdir(), prefix))
  tempDirs.push(dir)
  return dir
}

// --- fixture: a throwaway git repository with one reasoned commit ------------

const whyRoot = tempDir('cg-fixture-')
const storeSource = [
  'def open_store(path):',
  '    """Open the SQLite store."""',
  '    return sqlite3.connect(path)',
  '',
  'def close_store(conn):',
  '    """Close it."""',
  '    conn.close()',
  '',
].join('\n')
const adrSource = [
  '# ADR 001: Use SQLite',
  '',
  '## Decision',
  '',
  'Use SQLite as the store because it needs no server.',
  '',
  '## Alternatives',
  '',
  '- Dgraph: rejected because it requires Docker.',
  '',
].join('\n')
mkdirSync(join(whyRoot, 'src'), { recursive: true })
mkdirSync(join(whyRoot, 'docs', 'adr'), { recursive: true })
writeFileSync(join(whyRoot, 'src', 'store.py'), storeSource)
writeFileSync(join(whyRoot, 'docs', 'adr', '001-sqlite.md'), adrSource)
const git = args => execFileSync('git', ['-c', 'user.name=fixture', '-c', 'user.email=fixture@example.invalid', '-c', 'commit.gpgsign=false', ...args], {
  cwd: whyRoot,
  stdio: ['ignore', 'pipe', 'pipe'],
  windowsHide: true,
}).toString('utf8').trim()
git(['init', '-q', '-b', 'main'])
git(['add', '-A'])
git(['commit', '-q', '-m', 'feat: add the store because setup must stay offline'])

// Index the fixture through the plugin's own codegraph_index tool: this proves
// the tool really writes a graph the CLI can then read back.
const fixtureIndexed = await index.execute({ root: whyRoot, depth: 10 }, { signal: signal() })
check(fixtureIndexed.nodes >= 2 && fixtureIndexed.decisions >= 1, 'codegraph_index indexes the fixture repository and extracts decisions', JSON.stringify(fixtureIndexed))
check(existsSync(fixtureIndexed.database), 'codegraph_index reports an existing database')

// --- why: a bound line, the main path --------------------------------------

const bound = await why.execute({ location: 'src/store.py:1', root: whyRoot }, { signal: signal() })
check(bound.found === true && bound.binding === 'line', 'why(path:line) finds a line-bound decision', `${bound.found}/${bound.binding}`)
check(bound.node?.name === 'open_store' && bound.node?.file === 'src/store.py' && bound.node?.start === 1,
  'why returns the enclosing node', JSON.stringify(bound.node))
check(bound.decisions?.[0]?.content?.includes('store') && bound.decisions[0]?.source === 'commit',
  'why returns the commit decision', JSON.stringify(bound.decisions?.[0]?.content))
check(bound.decisions[0]?.reason?.includes('setup must stay offline'),
  'why keeps the stated reason', JSON.stringify(bound.decisions?.[0]?.reason))
const rendered = why.output.render({}, bound)[0]
check(rendered?.type === 'text' && rendered.text.includes('function open_store') && rendered.text.includes('source: commit'),
  'render includes node header and provenance')
lines.push(rendered.text.split('\n')[0])
check(!rendered.text.includes('nearby records are context'), 'line-bound render does not claim fallback context')

// --- why: symbol lookup and Session working directory ------------------------

const bySymbol = await why.execute({ location: 'open_store' }, { signal: signal(), agent: { cwd: whyRoot } })
check(bySymbol.found === true && bySymbol.binding === 'line' && bySymbol.node?.name === 'open_store',
  'why(symbol) resolves through the Session working directory', `${bySymbol.found}/${bySymbol.binding}/${bySymbol.node?.name}`)

// --- why: file-level fallback is labelled as context -------------------------

const nearby = await why.execute({ location: 'src/store.py:4', root: whyRoot }, { signal: signal() })
check(nearby.found === true && nearby.binding !== 'line', 'why(unbound line) falls back to nearby records', `${nearby.found}/${nearby.binding}`)
const nearbyText = why.output.render({}, nearby)[0].text
check(nearbyText.includes('nearby records are context, not a line-level decision'), 'fallback render clearly labels records as context')

// --- why: errors are explicit, never fabricated records ----------------------

let badLocation = null
try {
  await why.execute({ location: 'zzz_no_such_symbol' }, { signal: signal(), agent: { cwd: whyRoot } })
} catch (error) {
  badLocation = error.message
}
check(typeof badLocation === 'string' && badLocation.includes('zzz_no_such_symbol'), 'unknown location surfaces the CLI diagnostic', badLocation?.slice(0, 120))

const unindexedDir = tempDir('cg-noidx-')
writeFileSync(join(unindexedDir, 'a.py'), 'x = 1\n')
let noIndex = null
try {
  await why.execute({ location: 'a.py:1', root: unindexedDir }, { signal: signal() })
} catch (error) {
  noIndex = error.message
}
check(typeof noIndex === 'string' && /not indexed/i.test(noIndex) && noIndex.includes('codegraph_index'),
  'unindexed repository error names codegraph_index', noIndex?.slice(0, 140))

// --- index: a plain directory without git history -----------------------------

const indexDir = tempDir('cg-index-')
writeFileSync(join(indexDir, 'sample.py'), 'def greet(name):\n    """Say hello."""\n    return f"hi {name}"\n')
const indexed = await index.execute({ root: indexDir, depth: 5 }, { signal: signal() })
check(Number.isInteger(indexed.nodes) && indexed.nodes >= 1, 'index parses the sample repository', JSON.stringify(indexed))
check(indexed.database === join(indexDir, '.codegraph', 'graph.db') && existsSync(indexed.database), 'index reports the database it created')
check(index.output.render({}, indexed)[0].text.includes('Indexed:'), 'index render summarizes counts')

// --- unload cleans the registry ----------------------------------------------

for (const { dispose } of [...cleanups].reverse()) dispose()
check(registered.size === 0, 'disposers remove every registered tool')

for (const dir of tempDirs) {
  try {
    // Git marks its object files read-only; on Windows a recursive remove of
    // the fixture's .git directory fails until the attribute is cleared.
    if (process.platform === 'win32') {
      execFileSync('attrib', ['-R', join(dir, '*'), '/S', '/D'], { stdio: 'ignore', windowsHide: true })
    }
    rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 })
  } catch {
    console.warn(`  note: could not remove temp fixture ${dir}; it can be deleted manually`)
  }
}

if (failures > 0) {
  console.error(`\n${failures} check(s) failed`)
  process.exit(1)
}
console.log('\nOK: Host tools register, call the real CLI, and unload cleanly.')
console.log('Sample:', lines.join(' | '))
