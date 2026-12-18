// Run with the DSH Electron executable, ELECTRON_RUN_AS_NODE=1 and DSH_INSTALL_DIR
// set to the installation's app.asar/dsh directory. CODEGRAPH_CLI selects a 0.4+ CLI.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'

const { apply, Config } = await import(process.env.CODEGRAPH_TEST_ENTRY
  ? pathToFileURL(process.env.CODEGRAPH_TEST_ENTRY).href : './index.js')

const scratch = mkdtempSync(join(tmpdir(), 'codegraph-dsh-'))
const signal = () => new AbortController().signal
const cliPath = process.env.CODEGRAPH_CLI || 'codegraph'

function git(cwd, ...args) {
  return execFileSync('git', ['-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
    '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false', ...args], { cwd, encoding: 'utf8', windowsHide: true }).trim()
}

function fixture(name) {
  const root = join(scratch, name)
  const src = join(root, 'src')
  const docs = join(root, 'docs', 'adr')
  mkdirSync(src, { recursive: true })
  mkdirSync(docs, { recursive: true })
  const sample = 'def open_store(path):\n    return path\n'
  writeFileSync(join(src, 'store.py'), sample)
  writeFileSync(join(src, 'other.py'), 'def helper():\n    return None\n')
  writeFileSync(join(docs, '001-sqlite.md'), [
    '# ADR 001: Use SQLite', 'Scope: src/store.py', '',
    '## Decision', '', 'Use SQLite as the store because it needs no server.', '',
    '## Alternatives', '', '- Dgraph: rejected because it requires Docker.', '',
  ].join('\n'))
  git(root, 'init', '-q', '-b', 'main')
  git(root, 'add', '-A')
  git(root, 'commit', '-qm', 'feat: add the store because setup must stay offline')
  writeFileSync(join(root, 'LICENSE'), 'Example\n')
  git(root, 'add', 'LICENSE')
  git(root, 'commit', '-qm', 'Add license')
  return { root, src, sample, agent: { id: name, cwd: src } }
}

function boot(config, outcome = 'allowed-once', onProgress) {
  const tools = new Map()
  const disposers = []
  const jobs = []
  const approvals = []
  const prompts = []
  const services = {
    jobs: {
      start(spec) {
        const record = { ...spec, phases: [] }
        jobs.push(record)
        record.hooks = spec.run({ updateProgress(line) {
          record.phases.push(line)
          onProgress?.(record, line)
        } })
        return 'codegraph-' + jobs.length
      },
    },
    approval: {
      async request(request) {
        approvals.push(request)
        return outcome
      },
    },
  }
  const ctx = {
    tools: { register(tool) {
      assert.ok(!tools.has(tool.name))
      tools.set(tool.name, tool)
      return () => tools.delete(tool.name)
    } },
    systemPrompt: { section(section) { prompts.push(section); return () => {} } },
    workingDirectory: { ensure: async agent => agent.cwd },
    get: key => services[key],
    effect(action) {
      const dispose = action()
      if (typeof dispose === 'function') disposers.push(dispose)
    },
  }
  apply(ctx, Config['~standard'].validate(config).value)
  const run = (tool, args, agent, abort = signal()) => tools.get('codegraph_' + tool).execute(args, { agent, signal: abort })
  return { tools, jobs, approvals, prompts, run, dispose: () => disposers.reverse().forEach(dispose => dispose()) }
}

try {
  const app = boot({ cliPath })
  const { root, agent, src, sample } = fixture('仓库 one')
  const second = fixture('project two')

  assert.deepEqual([...app.tools.keys()], ['codegraph_why', 'codegraph_index', 'codegraph_status'])
  assert.equal(app.prompts[0].name, 'codegraph:why-hint')
  const before = await app.run('status', { language: 'zh' }, agent)
  assert.ok(before.compatible, 'Use CODEGRAPH_CLI to select CodeGraph 0.4+')
  assert.equal(before.root, root)
  assert.equal(before.index, 'missing')
  assert.equal(existsSync(before.database), false)

  const queries = await Promise.all([
    app.run('why', { location: 'open_store', language: 'zh' }, agent),
    app.run('why', { location: 'store.py:1' }, agent),
  ])
  const result = queries[0]
  assert.equal(result.status, 'direct', JSON.stringify(result))
  assert.equal(result.node.name, 'open_store')
  assert.ok(result.decisions.some(record => record.sourceRef.includes('001-sqlite') || record.reason.includes('offline')))
  assert.equal(queries[1].file, 'src/store.py')
  const ready = await app.run('status', {}, agent)
  assert.equal(ready.index, 'ready')
  assert.equal(ready.depth, 50)
  assert.equal(app.jobs.length, 1)
  assert.ok(app.jobs[0].phases[0].includes('索引') || app.jobs[0].phases[0].includes('index'))
  assert.ok(app.jobs[0].phases.some(phase => /保存|Saving/.test(phase)), JSON.stringify(app.jobs[0].phases))
  assert.equal((await app.jobs[0].hooks.done).status, 'completed')
  assert.match(app.tools.get('codegraph_why').output.render({}, result)[0].text, /直接依据/)

  const nearby = await app.run('why', { location: 'src/store.py:20', language: 'zh' }, agent)
  assert.equal(nearby.status, 'related', JSON.stringify(nearby))
  assert.equal(nearby.binding, 'file')
  assert.match(app.tools.get('codegraph_why').output.render({}, nearby)[0].text, /相关背景/)
  const none = await app.run('why', { location: 'LICENSE:1' }, agent)
  assert.equal(none.status, 'none')
  assert.equal(none.found, false)
  await assert.rejects(app.run('why', { location: join(second.src, 'store.py') + ':1' }, agent), /outside|不在/)

  writeFileSync(join(src, 'store.py'), 'def unrelated():\n    return 234\n')
  const stale = await app.run('why', { location: 'src/store.py:1', language: 'zh' }, agent)
  assert.equal(stale.status, 'stale')
  assert.equal(stale.decisions.length, 0)
  assert.equal(app.jobs.length, 1)
  writeFileSync(join(src, 'store.py'), sample)
  writeFileSync(join(src, 'duplicate.py'), 'def open_store(path):\n    return str(path)\n')
  git(root, 'add', 'src/duplicate.py')
  git(root, 'commit', '-qm', 'Add a second open_store')
  assert.equal((await app.run('status', {}, agent)).index, 'outdated')
  const ambiguity = await app.run('why', { location: 'open_store' }, agent)
  assert.equal(ambiguity.status, 'ambiguous')
  assert.ok(ambiguity.candidates.includes('src/duplicate.py:1'))
  assert.equal(app.jobs.length, 2)
  assert.equal((await app.run('status', {}, agent)).index, 'ready')
  assert.equal((await app.run('status', {}, second.agent)).index, 'missing')
  await assert.rejects(app.run('why', { location: 'zzz_no_such_symbol' }, agent), /zzz_no_such_symbol/)

  const manual = boot({ cliPath, autoIndex: false })
  assert.equal((await manual.run('why', { location: 'open_store' }, second.agent)).status, 'unindexed')
  assert.equal(existsSync(join(second.root, '.codegraph', 'graph.db')), false)
  await manual.run('index', { depth: 10 }, second.agent)
  assert.equal((await manual.run('status', {}, second.agent)).depth, 10)
  manual.dispose()
  assert.equal(manual.tools.size, 0)

  let cancelNext = true
  const cancelling = boot({ cliPath }, 'allowed-once', (job, phase) => {
    if (cancelNext && /Parsing code/.test(phase)) {
      cancelNext = false
      job.hooks.cancel()
    }
  })
  const third = fixture('project three')
  await assert.rejects(cancelling.run('why', { location: 'open_store', language: 'en' }, third.agent), /abort/i)
  assert.equal((await cancelling.jobs[0].hooks.done).status, 'killed')
  assert.equal((await cancelling.run('why', { location: 'open_store' }, third.agent)).status, 'direct')
  cancelling.dispose()
  app.dispose()
  console.log('Host checks passed: session roots, automatic index, real progress, cancelled job retry, update, stale source, ambiguity and localization.')

  if (process.env.CODEGRAPH_TEST_INSTALL === '1') {
    process.env.DSH_HOME = join(scratch, 'empty-harness')
    const missingCli = join(scratch, 'missing-codegraph')
    const newUser = fixture('fresh-install')
    const refusing = boot({ cliPath: missingCli }, 'rejected')
    assert.equal((await refusing.run('status', {}, newUser.agent)).compatible, false,
      'The clean installation check requires no compatible codegraph on PATH')
    await assert.rejects(refusing.run('why', { location: 'open_store' }, newUser.agent), /approved|确认/)
    assert.equal(refusing.approvals.length, 1)
    assert.equal(existsSync(process.env.DSH_HOME), false)
    refusing.dispose()
    const fresh = boot({ cliPath: missingCli })
    const answer = await fresh.run('why', { location: 'open_store', language: 'zh' }, newUser.agent)
    assert.equal(answer.status, 'direct')
    assert.equal(fresh.approvals.length, 1)
    assert.equal(fresh.jobs.length, 2)
    assert.equal((await fresh.run('status', {}, newUser.agent)).version, '0.4.0')
    await fresh.run('why', { location: 'src/store.py:1' }, newUser.agent)
    assert.equal(fresh.approvals.length, 1)
    console.log('Fresh install passed: declined approval, verified wheel, isolated Python environment and reuse on next query.')
    fresh.dispose()
  }
} finally {
  if (process.platform === 'win32') {
    // Git creates read-only object files on Windows. Scope cleanup to this fixture.
    const escaped = scratch.replaceAll("'", "''")
    execFileSync('powershell.exe', ['-NoProfile', '-Command',
      "Get-ChildItem -LiteralPath '" + escaped + "' -Recurse -Force -File | ForEach-Object { $_.IsReadOnly = $false }"],
    { windowsHide: true })
  }
  rmSync(scratch, { recursive: true, force: true })
}
