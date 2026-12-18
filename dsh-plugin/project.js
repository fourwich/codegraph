import { existsSync, realpathSync, statSync } from 'node:fs'
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { runCodeGraph, runFile, text } from './runtime.js'

const dbPath = root => join(root, '.codegraph', 'graph.db')
const defaultDepth = 50

async function git(cwd, args, signal) {
  try {
    const result = await runFile('git', ['-c', 'core.quotepath=false', ...args], { cwd, signal, timeout: 5000 })
    return { ok: true, stdout: result.stdout.trim() }
  } catch (error) {
    signal?.throwIfAborted()
    return { ok: false, stdout: '', code: error.code }
  }
}

export async function projectAt(base, suppliedRoot, signal, language) {
  const directory = resolve(base, suppliedRoot || '.')
  if (!statSync(directory, { throwIfNoEntry: false })?.isDirectory()) {
    throw new Error(text(language, '找不到项目目录', 'Project directory does not exist') + '\n' + directory)
  }
  const top = await git(directory, ['rev-parse', '--show-toplevel'], signal)
  const gitRoot = top.ok
  let root = realpathSync(gitRoot ? top.stdout : directory)
  if (!gitRoot && !suppliedRoot) {
    // Preserve the CLI’s discovery of an indexed non-Git folder from a subdirectory.
    for (let parent = root; ; parent = dirname(parent)) {
      if (existsSync(dbPath(parent))) {
        root = parent
        break
      }
      if (dirname(parent) === parent) break
    }
  }
  return { root, gitRoot, directory, database: dbPath(root) }
}

export async function indexStatus(project, signal) {
  if (!existsSync(project.database)) return { status: 'missing' }
  let state
  let db
  try {
    db = new DatabaseSync(project.database, { readOnly: true })
    const row = db.prepare('SELECT payload FROM index_state WHERE id = 1').get()
    state = row && JSON.parse(row.payload)
  } catch {
    // Earlier CodeGraph versions have no index metadata.
    return { status: 'outdated' }
  } finally {
    db?.close()
  }
  const depth = Number.isInteger(state?.depth) && state.depth > 0 ? state.depth : undefined
  if (!state) return { status: 'outdated' }
  if (project.gitRoot) {
    const head = await git(project.root, ['rev-parse', '--verify', 'HEAD'], signal)
    if (head.ok && state.head !== head.stdout) return { status: 'outdated', depth }
  }
  return { status: 'ready', depth }
}

function isWithin(root, file) {
  const remainder = relative(root, file)
  return remainder !== '..' && !remainder.startsWith('..' + sep) && !isAbsolute(remainder)
}

export function normalizeLocation(value, project, language) {
  const position = /^(.+):(\d+)$/.exec(value)
  if (!position) return value
  const [ , file, line ] = position
  if (Number(line) < 1 || !Number.isSafeInteger(Number(line))) {
    throw new Error(text(language, '行号必须为正整数。', 'Use a positive line number.'))
  }
  let absolute = resolve(project.root, file)
  if (!existsSync(absolute) && !isAbsolute(file) && project.directory !== project.root) {
    const fromSession = resolve(project.directory, file)
    if (existsSync(fromSession)) absolute = fromSession
  }
  const canonical = existsSync(absolute) ? realpathSync(absolute) : absolute
  if (!isWithin(project.root, canonical)) {
    throw new Error(text(language, '该文件不在当前项目中。请在文件所属的项目中查询。',
      'This file is outside the current project. Query it from the session for that project.'))
  }
  if (!statSync(canonical, { throwIfNoEntry: false })?.isFile()) {
    throw new Error(text(language, '找不到源码文件。请检查路径或改用函数名。', 'Source file not found. Check the path or use a symbol name.')
      + '\n' + file)
  }
  return relative(project.root, canonical).split(sep).join('/') + ':' + line
}

export async function hasUncommittedSource(project, file, signal) {
  if (!project.gitRoot) return false
  if (typeof file !== 'string' || !file || !isWithin(project.root, resolve(project.root, file))) return true
  const tracked = await git(project.root, ['ls-tree', '--name-only', 'HEAD', '--', ':(literal)' + file], signal)
  if (!tracked.ok || !tracked.stdout) return true
  const unchanged = await git(project.root, ['diff', '--quiet', 'HEAD', '--', ':(literal)' + file], signal)
  return !unchanged.ok
}

export async function indexProject(cli, project, depth, options, progress) {
  const phases = [
    ['Read Git history', '正在读取 Git 历史', 'Reading Git history'],
    ['Parse snapshots', '正在解析代码', 'Parsing code'],
    ['Extract and bind decisions', '正在提取决策记录', 'Extracting decision records'],
    ['Save graph', '正在保存索引', 'Saving the index'],
  ]
  progress(text(options.language, '正在准备项目索引', 'Preparing the project index'))
  let phase = -1
  let tail = ''
  const output = await runCodeGraph(cli, ['index', project.root, '--depth', String(depth ?? defaultDepth), '--jobs', '1', '--json'], {
    ...options,
    cwd: project.root,
    // Rich normally suppresses intermediate output in a pipe.
    env: { TTY_COMPATIBLE: '1', TTY_INTERACTIVE: '1', COLUMNS: '120' },
    onOutput(chunk) {
      const visible = tail + chunk
      for (let index = phase + 1; index < phases.length; index++) {
        const [token, zh, en] = phases[index]
        if (visible.includes(token)) {
          phase = index
          progress(text(options.language, zh, en))
        }
      }
      tail = visible.slice(-100)
    },
  })
  let payload
  try {
    payload = JSON.parse(output)
  } catch {
    throw new Error(text(options.language, 'CodeGraph 没有返回有效的索引结果。请重试。',
      'CodeGraph did not return an index result. Retry the query.'))
  }
  options.signal.throwIfAborted()
  return { nodes: payload.nodes, edges: payload.edges, decisions: payload.decisions, database: project.database }
}
