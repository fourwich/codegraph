/**
 * CodeGraph tools for DeepSeek Harness (DSH 0.3+).
 *
 * CodeGraph answers "why is this line here?" by linking a source line to the
 * decision record that explains it — an ADR, a changelog entry, or a commit body
 * that states a reason. This plugin exposes that lookup to the agent as two tools:
 * index a repository, and ask why a location exists.
 *
 * Every card comes from running the installed `codegraph` CLI. The plugin adds no
 * interpretation of its own, and reports "no record" rather than guessing when a
 * project wrote nothing down.
 *
 * DSH 0.3 notes:
 * - `agent.ctx` is already scoped to the agent. A plugin that registers its tools
 *   once, from its own context, reaches every agent whose native root does not
 *   deliberately restrict its tool list (for example the `chat` preset's allow-list).
 *   Re-registering on each agent's scope is neither needed nor safe: duplicate names
 *   in one scope are ambiguous.
 * - `tools.register(tool)` returns the exact disposer; wrapping it in `ctx.effect`
 *   ties the registration to this plugin's fiber so HMR unload cleans it up.
 *
 * @module dsh-codegraph
 */

import { execFile } from 'node:child_process'
import { appendFileSync, existsSync, mkdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, isAbsolute, join, resolve } from 'node:path'
import { promisify } from 'node:util'
import z from '@deepseek-ai/schemastery'

const run = promisify(execFile)

/** This module's own require, for resolving the host's peer packages synchronously. */
const selfRequire = createRequire(import.meta.url)

/**
 * Activation trace.
 *
 * A plugin can be installed, listed, and report success while its module is never
 * evaluated, and "loaded but inactive" looks identical from the outside. These
 * markers make the difference observable. A failure to write is ignored.
 */
const TRACE = join(process.env.TEMP || '.', 'codegraph-plugin-load.log')

function trace(step) {
  try {
    mkdirSync(dirname(TRACE), { recursive: true })
    appendFileSync(TRACE, `${new Date().toISOString()} ${step}\n`)
  } catch {
    // Never let diagnostics break activation.
  }
}

trace('module-evaluated')

export const name = 'codegraph'

/**
 * Services this plugin needs.
 *
 * `tools` is the registry, `systemPrompt` carries the usage hint, and
 * `workingDirectory` resolves the Session's current repository when the caller
 * does not pass an explicit `root`.
 */
export const inject = ['tools', 'systemPrompt', 'workingDirectory']

/**
 * Tunable values live in the row's `config` so a user can change them.
 *
 * This must be a schemastery schema: the Loader validates the row's config before
 * calling `apply`. Schemastery 3.19+ exposes the Standard Schema interface DSH uses.
 */
export const Config = z.object({
  cliPath: z.string().default('codegraph').description(
    'Executable or command name that resolves to the codegraph CLI.',
  ),
  timeoutMs: z.number().default(120000).description(
    'How long one CLI invocation may run before it is killed.',
  ),
})

/**
 * Resolve `defineTool` synchronously from the running DSH installation.
 *
 * `@deepseek-ai/dsh-tools` is provided by the Harness, not installed beside this
 * plugin. `DSH_INSTALL_DIR` points at the `@deepseek-ai/dsh` package inside the app;
 * resolving from there keeps `apply` synchronous and avoids bundling a second copy
 * of the tool contract.
 */
function resolveDefineTool() {
  const candidates = []
  if (process.env.DSH_INSTALL_DIR) candidates.push(join(process.env.DSH_INSTALL_DIR, 'package.json'))
  try {
    candidates.push(selfRequire.resolve('@deepseek-ai/dsh-tools/package.json'))
  } catch {
    // The host package is normally found through DSH_INSTALL_DIR; this is a fallback.
  }
  for (const anchor of candidates) {
    try {
      const hostRequire = createRequire(anchor)
      const entry = hostRequire.resolve('@deepseek-ai/dsh-tools')
      const mod = selfRequire(entry)
      if (typeof mod.defineTool === 'function') return mod.defineTool
    } catch {
      // Try the next anchor.
    }
  }
  throw new Error(
    'dsh-codegraph could not resolve @deepseek-ai/dsh-tools from the running DeepSeek Harness installation.',
  )
}

/**
 * Run the CLI and return stdout.
 *
 * `codegraph why` exits 1 when it has no decision record. That is an answer, not
 * a failure, so for `why` exit code 1 returns stdout instead of throwing. Every
 * other non-zero exit is a real error.
 */
async function callCli(cliPath, args, options) {
  const { timeoutMs, cwd, signal, allowExitCodeOne = false } = options
  try {
    const { stdout } = await run(cliPath, args, {
      cwd,
      timeout: timeoutMs,
      maxBuffer: 8 * 1024 * 1024,
      windowsHide: true,
      encoding: 'utf8',
      signal,
    })
    return stdout
  } catch (error) {
    if (allowExitCodeOne && Number(error?.code) === 1) return error.stdout ?? ''
    if (error?.name === 'AbortError' || error?.code === 'ABORT_ERR') throw error

    const stderr = typeof error?.stderr === 'string' ? error.stderr : ''
    const stdout = typeof error?.stdout === 'string' ? error.stdout : ''
    const detail = (stderr || stdout || error?.message || '').trim()
    const missing =
      error?.code === 'ENOENT'
      || /spawn .* ENOENT/i.test(detail)
      || detail.includes('not recognized')
      || detail.includes('not found')
    if (missing) {
      throw new Error(
        `codegraph CLI could not be started (tried \`${cliPath}\` in ${cwd}). `
        + 'Install it with `pip install codegraphx`, or set this plugin\'s `cliPath` '
        + 'to the executable\'s full path. '
        + `Detail: ${detail.slice(0, 300)}`,
      )
    }
    if (error?.killed || error?.signal === 'SIGTERM' || error?.code === 'ETIMEDOUT') {
      throw new Error(
        `codegraph did not finish within ${timeoutMs} ms; raise the plugin's timeoutMs.`,
      )
    }
    throw new Error(detail.slice(0, 1200) || `codegraph exited with code ${error?.code ?? 'unknown'}.`)
  }
}

/** Parse the CLI's JSON payload, tolerating leading or trailing non-JSON lines. */
function parseJson(text) {
  const trimmed = (text ?? '').trim()
  if (!trimmed) return null
  const start = trimmed.indexOf('{')
  if (start < 0) return null
  try {
    return JSON.parse(trimmed.slice(start))
  } catch {
    const end = trimmed.lastIndexOf('}')
    if (end > start) {
      try {
        return JSON.parse(trimmed.slice(start, end + 1))
      } catch {
        return null
      }
    }
    return null
  }
}

/** One decision reduced to what a reader needs to judge it. */
function summarizeDecision(decision) {
  return {
    content: typeof decision?.content === 'string' ? decision.content : '',
    reason: typeof decision?.reason === 'string' ? decision.reason : '',
    alternatives: Array.isArray(decision?.alternatives)
      ? decision.alternatives.map(item => String(item))
      : [],
    status: typeof decision?.status === 'string' ? decision.status : '',
    source: typeof decision?.source === 'string' ? decision.source : '',
    sourceRef: typeof decision?.source_ref === 'string' ? decision.source_ref : '',
    date: typeof decision?.timestamp === 'string' ? decision.timestamp.slice(0, 10) : '',
    tier: typeof decision?.tier === 'string' ? decision.tier : '',
  }
}

/** The Session's current repository, or the host process directory outside an Agent call. */
async function sessionDirectory(ctx, exec) {
  if (exec?.agent && ctx?.workingDirectory && typeof ctx.workingDirectory.ensure === 'function') {
    return await ctx.workingDirectory.ensure(exec.agent, exec.signal)
  }
  return process.cwd()
}

/**
 * Register the CodeGraph tools and their usage hint.
 *
 * Registration is global to this plugin's fiber: every Agent whose native tool root
 * inherits unscoped registrations sees both tools. Presets that install an explicit
 * `allow` list (the shipped `chat` preset admits only web tools) keep their own
 * restriction; this plugin does not override a deployment's tool policy.
 *
 * @param ctx - plugin context carrying `tools`, `systemPrompt`, and `workingDirectory`.
 * @param config - the row's configuration, validated against {@link Config}.
 */
export function apply(ctx, config) {
  trace('apply-entered')
  const defineTool = resolveDefineTool()
  trace('define-tool-loaded')

  const cliPath = typeof config?.cliPath === 'string' && config.cliPath.trim().length > 0
    ? config.cliPath.trim()
    : 'codegraph'
  const timeoutMs = typeof config?.timeoutMs === 'number' && Number.isFinite(config.timeoutMs) && config.timeoutMs > 0
    ? config.timeoutMs
    : 120000

  const tools = [
    buildWhyTool(defineTool, ctx, cliPath, timeoutMs),
    buildIndexTool(defineTool, ctx, cliPath, timeoutMs),
  ]
  for (const tool of tools) {
    ctx.effect(() => ctx.tools.register(tool), `codegraph: ${tool.name}`)
    trace(`tool-registered ${tool.name}`)
  }

  // Tell the agent when to reach for the tool. Without this the tool exists but a
  // model has no reason to prefer it over reading the code and guessing, which is
  // the behaviour the whole project exists to replace. Order 2200 sits with the
  // other code-intelligence tool guidance (TOOL_LSP).
  ctx.effect(
    () => ctx.systemPrompt.section({
      name: 'codegraph:why-hint',
      order: 2200,
      text:
        'When the user asks why a line of code is written a certain way — rather than '
        + 'what it does — call `codegraph_why` with `path:line` (or an exact symbol name) '
        + 'instead of inferring from the code. It returns the decision the project recorded '
        + '(an ADR, a changelog entry, or a commit message stating a reason), or found:false '
        + 'when the project wrote nothing down. Report found:false as an answer; never invent '
        + 'a rationale. When a card has binding "file", "dir", or "commit", say it is nearby '
        + 'context rather than a decision bound to that exact line. Index the repository with '
        + '`codegraph_index` first if the tool reports that no graph is indexed yet.',
    }),
    'codegraph: why-hint',
  )
  trace('prompt-section-registered')
  trace('tools-registered')
}

function buildWhyTool(defineTool, ctx, cliPath, timeoutMs) {
  return defineTool({
    name: 'codegraph_why',
    description:
      'Explain why a line of code exists, from the repository\'s own decision records: ADRs, changelog entries, and commit messages that state a reason or a rejected alternative. '
      + 'Accepts a location as `path:line` or an exact symbol name. '
      + 'Returns the decision bound to that line (binding "line"), or the nearby records governing the file, commit, or directory (binding "file", "commit", or "dir") when nothing is bound to the exact line. '
      + 'Use it before changing unfamiliar code, and prefer it over inferring intent from the code alone. '
      + 'Returns found=false when the project recorded no rationale — that is the honest answer, not a failure. '
      + 'The repository must be indexed first with codegraph_index.',
    parameters: {
      location: {
        type: 'string',
        required: true,
        description: 'A location as `path:line` (absolute or relative to the repository root), or an exact symbol name such as `replace_graph_rows`. Example: `src/app.py:42`.',
      },
      root: {
        type: 'string',
        description: 'Repository root to search. Defaults to the Session working directory; the database is found by walking up from it.',
      },
    },
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: {
          found: { type: 'boolean', required: true },
          binding: { type: 'string', required: true },
          node: {
            type: 'object',
            additionalProperties: false,
            properties: {
              name: { type: 'string', required: true },
              kind: { type: 'string', required: true },
              file: { type: 'string', required: true },
              start: { type: 'integer', required: true },
              end: { type: 'integer', required: true },
            },
          },
          decisions: {
            type: 'array',
            required: true,
            items: {
              type: 'object',
              additionalProperties: false,
              properties: {
                content: { type: 'string', required: true },
                reason: { type: 'string', required: true },
                alternatives: { type: 'array', required: true, items: { type: 'string' } },
                status: { type: 'string', required: true },
                source: { type: 'string', required: true },
                sourceRef: { type: 'string', required: true },
                date: { type: 'string', required: true },
                tier: { type: 'string', required: true },
              },
            },
          },
        },
      },
      render: (_args, value) => {
        const lines = []
        if (value.node) {
          lines.push(
            `${value.node.kind} ${value.node.name} — ${value.node.file}:${value.node.start}-${value.node.end}`,
          )
        }
        if (!value.found) {
          lines.push('No decision record for this location — the project wrote down no rationale here.')
        } else {
          if (value.binding === 'file' || value.binding === 'dir' || value.binding === 'commit') {
            lines.push('Nothing is bound to this exact line; these nearby records are context, not a line-level decision:')
          }
          value.decisions.forEach((decision, index) => {
            lines.push(`${index + 1}. ${decision.content}`)
            if (decision.reason && decision.reason !== decision.content) {
              lines.push(`   reason: ${decision.reason}`)
            }
            if (decision.alternatives.length) {
              lines.push(`   rejected: ${decision.alternatives.join(' | ')}`)
            }
            const provenance = [decision.source, decision.sourceRef, decision.status, decision.date]
              .filter(part => part && part.length > 0)
              .join(' · ')
            if (provenance) lines.push(`   source: ${provenance}`)
          })
        }
        return [{ type: 'text', text: lines.join('\n') }]
      },
    },
    isConcurrencySafe: () => true,
    presentCall: (args) => ({
      card: 'generic',
      title: 'Why this line exists',
      kind: 'read',
      rawInput: { location: args.location, ...(args.root ? { root: args.root } : {}) },
    }),
    async execute(args, exec) {
      const location = typeof args.location === 'string' ? args.location.trim() : ''
      if (!location) throw new Error('location must be a non-empty `path:line` or symbol name.')
      const rootArg = typeof args.root === 'string' ? args.root.trim() : ''
      const base = await sessionDirectory(ctx, exec)
      const cwd = rootArg ? (isAbsolute(rootArg) ? rootArg : resolve(base, rootArg)) : base
      exec?.signal?.throwIfAborted?.()

      const out = await callCli(cliPath, ['why', location, '--json'], {
        timeoutMs,
        cwd,
        signal: exec?.signal,
        allowExitCodeOne: true,
      })
      const payload = parseJson(out)
      if (payload === null) {
        throw new Error(
          'codegraph why returned no JSON. Check that the codegraph CLI runs, and index the repository first with codegraph_index.',
        )
      }
      if (typeof payload.error === 'string' && payload.error.length > 0) {
        if (/no indexed graph/i.test(payload.error)) {
          throw new Error(
            `Repository is not indexed yet (${cwd}). Call codegraph_index with that root first. (${payload.error})`,
          )
        }
        const candidates = Array.isArray(payload.candidates) && payload.candidates.length > 0
          ? ` Candidates: ${payload.candidates.join(', ')}`
          : ''
        throw new Error(`${payload.error}${candidates}`)
      }

      const bound = Array.isArray(payload.decisions) ? payload.decisions : []
      const related = Array.isArray(payload.related) ? payload.related : []
      const chosen = bound.length > 0 ? bound : related
      const node = payload.node
      return {
        found: chosen.length > 0,
        binding: typeof payload.binding === 'string' && payload.binding.length > 0 ? payload.binding : 'none',
        ...(node && typeof node === 'object'
          ? {
              node: {
                name: String(node.name ?? ''),
                kind: String(node.kind ?? ''),
                file: String(node.file_path ?? ''),
                start: Number.isFinite(node.line_start) ? node.line_start : 0,
                end: Number.isFinite(node.line_end) ? node.line_end : 0,
              },
            }
          : {}),
        decisions: chosen.slice(0, 5).map(summarizeDecision),
      }
    },
  })
}

function buildIndexTool(defineTool, ctx, cliPath, timeoutMs) {
  return defineTool({
    name: 'codegraph_index',
    description:
      'Index a repository so codegraph_why can answer questions about it. '
      + 'Parses the code with tree-sitter, walks the git history, and extracts decision records into `<root>/.codegraph/graph.db`. '
      + 'Run it once per repository before asking why. Takes a few seconds per hundred commits.',
    parameters: {
      root: {
        type: 'string',
        required: true,
        description: 'Repository root to index. Relative paths resolve against the Session working directory.',
      },
      depth: {
        type: 'integer',
        description: 'How many commits of history to read. Deeper history finds older decisions and takes longer. Defaults to 50.',
      },
    },
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: {
          nodes: { type: 'integer', required: true },
          edges: { type: 'integer', required: true },
          decisions: { type: 'integer', required: true },
          database: { type: 'string', required: true },
        },
      },
      render: (_args, value) => [{
        type: 'text',
        text: `Indexed: ${value.nodes} nodes, ${value.edges} edges, ${value.decisions} decision records.\nDatabase: ${value.database}`,
      }],
    },
    presentCall: (args) => ({
      card: 'generic',
      title: 'Index a repository',
      kind: 'other',
      rawInput: { root: args.root, depth: args.depth },
    }),
    async execute(args, exec) {
      const rootArg = typeof args.root === 'string' ? args.root.trim() : ''
      if (!rootArg) throw new Error('root must be a non-empty repository path.')
      const depth = args.depth ?? 50
      if (!Number.isInteger(depth) || depth < 1) throw new Error('depth must be a positive integer.')
      const base = await sessionDirectory(ctx, exec)
      const root = isAbsolute(rootArg) ? rootArg : resolve(base, rootArg)
      if (!existsSync(root)) throw new Error(`Repository root does not exist: ${root}`)
      exec?.signal?.throwIfAborted?.()

      const out = await callCli(cliPath, ['index', root, '--depth', String(depth), '--json'], {
        timeoutMs,
        cwd: root,
        signal: exec?.signal,
      })
      const payload = parseJson(out)
      if (payload === null) {
        throw new Error('codegraph index returned no JSON; check that the CLI ran successfully.')
      }
      const indexedRoot = typeof payload.root === 'string' && payload.root.length > 0 ? payload.root : root
      return {
        nodes: Number(payload.nodes) || 0,
        edges: Number(payload.edges) || 0,
        decisions: Number(payload.decisions) || 0,
        database: join(indexedRoot, '.codegraph', 'graph.db'),
      }
    },
  })
}
