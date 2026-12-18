import { execFile } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, rename, rm, writeFile } from 'node:fs/promises'
import { homedir, tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { stripVTControlCharacters, promisify } from 'node:util'

const exec = promisify(execFile)
const version = '0.4.0'
const wheel = 'codegraphx-0.4.0-py3-none-any.whl'
const wheelUrl = 'https://github.com/fourwich/codegraph/releases/download/v0.4.0/' + wheel
const wheelDigest = 'e6285d5402dbf599834e48cdbc9739eba5e032a1dcfc9c415b0b2a079a881e2c'
const windows = process.platform === 'win32'
const harnessHome = () => resolve(process.env.DSH_HOME || join(homedir(), '.dsh'))
const cacheDir = () => join(harnessHome(), 'plugin-data', 'dsh-codegraph')
const managedDir = () => join(cacheDir(), 'venv-' + version)
const venvPython = directory => join(directory, windows ? 'Scripts' : 'bin', windows ? 'python.exe' : 'python')

export const text = (language, zh, en) => language === 'zh' ? zh : en
export function languageOf(value) {
  const locale = value || process.env.CODEGRAPH_LANG || process.env.LC_ALL || process.env.LANG
    || Intl.DateTimeFormat().resolvedOptions().locale
  return /^zh(?:[-_.]|$)/i.test(locale) ? 'zh' : 'en'
}

export function runFile(file, args, options) {
  const { onOutput, env, ...rest } = options
  rest.signal?.throwIfAborted()
  const result = exec(file, args, {
    encoding: 'utf8',
    windowsHide: true,
    maxBuffer: 8 * 1024 * 1024,
    ...rest,
    env: { ...process.env, PYTHONIOENCODING: 'utf-8', ...env },
  })
  if (onOutput) result.child.stderr?.on('data', chunk => onOutput(stripVTControlCharacters(String(chunk))))
  return result
}

export async function runCodeGraph(cli, args, options, jsonWhy = false) {
  try {
    const { stdout } = await runFile(cli.file, [...cli.args, ...args], options)
    return stdout
  } catch (error) {
    options.signal?.throwIfAborted()
    if (jsonWhy && [1, 2].includes(error.code) && error.stdout?.trim().startsWith('{')) return error.stdout
    if (error.killed) {
      throw new Error(text(options.language, 'CodeGraph 运行超时，可重试或调大插件设置中的 timeoutMs。',
        'CodeGraph timed out. Retry or increase timeoutMs in the plugin settings.'))
    }
    throw new Error(stripVTControlCharacters((error.stderr || error.stdout || error.message).trim()).slice(-1200))
  }
}

function managedCli(directory = managedDir()) {
  return { file: venvPython(directory), args: ['-I', '-m', 'codegraph.cli'] }
}

async function identify(cli, signal) {
  try {
    const { stdout } = await runFile(cli.file, [...cli.args, '--version'], { cwd: tmpdir(), signal, timeout: 10000 })
    const match = stdout.trim().match(/^codegraph (\d+)\.(\d+)\.(\d+)$/i)
    return match && { ...cli, version: match[0].split(' ')[1], compatible: +match[1] === 0 && +match[2] >= 4 }
  } catch {
    signal?.throwIfAborted()
    return null
  }
}

export async function findCli(configured, signal) {
  const selected = configured ? await identify({ file: configured, args: [] }, signal) : null
  if (selected?.compatible) return selected
  const managed = existsSync(venvPython(managedDir())) ? await identify(managedCli(), signal) : null
  if (managed?.compatible) return managed
  const onPath = configured !== 'codegraph' ? await identify({ file: 'codegraph', args: [] }, signal) : null
  return onPath?.compatible ? onPath : (selected ?? onPath)
}

async function findPython(signal) {
  const resources = [process.env.DSH_PRIMARY_RUNTIME, join(harnessHome(), 'dsh-runtimes', 'dsh-primary-runtime')]
  if (process.versions.electron) {
    const appResources = process.resourcesPath || join(dirname(process.execPath), 'resources')
    resources.push(join(appResources, 'runtime', 'primary-runtime'))
  }
  const runtimes = resources.filter(Boolean).flatMap(root => (
    windows
      ? [{ file: join(root, 'dependencies', 'python', 'python.exe'), args: [] }]
      : ['python3', 'python'].map(name => ({ file: join(root, 'dependencies', 'python', 'bin', name), args: [] }))
  ))
  const system = windows ? [{ file: 'py', args: ['-3'] }, { file: 'python', args: [] }]
    : [{ file: 'python3', args: [] }]
  for (const candidate of [...runtimes, ...system]) {
    try {
      await runFile(candidate.file, [...candidate.args, '-I', '-c',
        'import sys, venv; sys.exit(not ((3, 10) <= sys.version_info[:2]))'], {
        cwd: tmpdir(), signal, timeout: 5000,
      })
      return candidate
    } catch {
      signal?.throwIfAborted()
    }
  }
  return null
}

export async function installCli(language, signal, progress) {
  const python = await findPython(signal)
  if (!python) throw new Error(text(language, '请安装 Python 3.10 或更新版本，或在设置中填写 cliPath。',
    'Install Python 3.10 or later, or configure cliPath with an existing CodeGraph executable.'))

  await mkdir(cacheDir(), { recursive: true })
  const staging = await mkdtemp(join(cacheDir(), 'setup-'))
  const environment = join(staging, 'venv')
  const wheelPath = join(staging, wheel)
  const timeout = 300000
  const options = { cwd: staging, signal, timeout }

  try {
    progress(text(language, '正在下载 CodeGraph 0.4.0', 'Downloading CodeGraph 0.4.0'))
    const response = await fetch(wheelUrl, { signal: AbortSignal.any([signal, AbortSignal.timeout(60000)]) })
    if (!response.ok) throw new Error('GitHub HTTP ' + response.status)
    const bytes = Buffer.from(await response.arrayBuffer())
    if (createHash('sha256').update(bytes).digest('hex') !== wheelDigest) {
      throw new Error(text(language, '安装包完整性校验失败。', 'CodeGraph package checksum mismatch.'))
    }
    await writeFile(wheelPath, bytes, { signal })

    progress(text(language, '正在创建独立的 Python 环境', 'Creating the plugin’s Python environment'))
    await runFile(python.file, [...python.args, '-I', '-m', 'venv', environment], options)
    progress(text(language, '正在安装 CodeGraph 和依赖', 'Installing CodeGraph and its dependencies'))
    await runFile(venvPython(environment), ['-I', '-m', 'pip', '--isolated', '--disable-pip-version-check',
      '--no-input', 'install', '--timeout', '20', '--retries', '2', '--index-url', 'https://pypi.org/simple', '--only-binary=:all:', wheelPath], options)
    const installed = await identify(managedCli(environment), signal)
    if (installed?.version !== version) throw new Error('CodeGraph ' + version + ' failed its CLI check.')

    signal.throwIfAborted()
    try {
      await rename(environment, managedDir())
    } catch (error) {
      // A second DSH process may have installed the same version in the meantime.
      const existing = await identify(managedCli(), signal)
      if (existing?.version !== version) throw error
    }
    const published = await identify(managedCli(), signal)
    if (published?.version !== version) throw new Error('The installed CodeGraph executable could not be verified.')
    return published
  } catch (error) {
    signal.throwIfAborted()
    const details = stripVTControlCharacters((error.stderr || error.message).trim())
    throw new Error(text(language, 'CodeGraph 安装失败。请检查网络后重新提问。', 'CodeGraph installation failed. Check your connection and retry.')
      + '\n' + details.slice(-800))
  } finally {
    await rm(staging, { recursive: true, force: true, maxRetries: 3 }).catch(() => {})
  }
}
