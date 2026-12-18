import { appendFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { isAbsolute, join } from 'node:path'
import { tmpdir } from 'node:os'
import z from '@deepseek-ai/schemastery'
import { createOperations } from './operation.js'
import { hasUncommittedSource, indexProject, indexStatus, normalizeLocation, projectAt } from './project.js'
import { findCli, installCli, languageOf, runCodeGraph, text } from './runtime.js'

export const name = 'codegraph'
export const inject = ['tools', 'systemPrompt', 'workingDirectory']

export const Config = z.object({
  cliPath: z.string().default('codegraph').description('Executable name or absolute path of CodeGraph 0.4 or later.'),
  timeoutMs: z.number().default(120000).description('Maximum runtime in milliseconds for an index or query.'),
  autoIndex: z.boolean().default(true).description('Build or update the project index when asking why.'),
  language: z.union(['auto', 'zh', 'en']).default('auto').description('Tool cards and diagnostics language.'),
})

const selfRequire = createRequire(import.meta.url)
function resolveDefineTool() {
  const anchors = process.env.DSH_INSTALL_DIR ? [join(process.env.DSH_INSTALL_DIR, 'package.json'), import.meta.url] : [import.meta.url]
  for (const anchor of anchors) {
    try {
      const hostRequire = createRequire(anchor)
      const { defineTool } = selfRequire(hostRequire.resolve('@deepseek-ai/dsh-tools'))
      if (typeof defineTool === 'function') return defineTool
    } catch {
      // Try the host package exposed to this plugin next.
    }
  }
  throw new Error('dsh-codegraph could not resolve @deepseek-ai/dsh-tools from the running Harness.')
}

const rootParameter = { type: 'string', description: 'Project directory. Defaults to the current session’s project.' }
const languageParameter = { type: 'string', enum: ['zh', 'en'], description: 'Use the language of the user’s question.' }
const string = (required = true) => ({ type: 'string', ...(required && { required: true }) })
const integer = (required = true) => ({ type: 'integer', ...(required && { required: true }) })
const bool = { type: 'boolean', required: true }
const strings = { type: 'array', required: true, items: { type: 'string' } }
const object = properties => ({ type: 'object', additionalProperties: false, properties })
const whySchema = object({
  found: bool,
  binding: string(),
  status: string(),
  language: string(),
  message: string(false),
  file: string(false),
  line: integer(false),
  candidates: { type: 'array', items: { type: 'string' } },
  node: object({ name: string(), kind: string(), file: string(), start: integer(), end: integer() }),
  decisions: {
    type: 'array',
    required: true,
    items: object({
      content: string(), reason: string(), alternatives: strings, status: string(),
      source: string(), sourceRef: string(), date: string(), tier: string(),
    }),
  },
})

function summarizeDecision(record) {
  return {
    content: String(record.content ?? ''),
    reason: String(record.reason ?? ''),
    alternatives: Array.isArray(record.alternatives) ? record.alternatives.map(String) : [],
    status: String(record.status ?? ''),
    source: String(record.source ?? ''),
    sourceRef: String(record.source_ref ?? ''),
    date: String(record.timestamp ?? '').slice(0, 10),
    tier: String(record.tier ?? ''),
  }
}

function whyCard(_args, value) {
  const t = (zh, en) => text(value.language, zh, en)
  const labels = {
    direct: t('直接依据', 'Direct evidence'),
    related: t('相关背景', 'Related context'),
    none: t('暂无记录', 'No recorded rationale'),
    stale: t('需要更新', 'Index needs an update'),
    unindexed: t('需要索引', 'Index needed'),
    ambiguous: t('请选择代码位置', 'Choose a code location'),
  }
  const lines = [labels[value.status]]
  if (value.node) {
    lines.push(value.node.name + ' · ' + value.node.file + ':' + value.node.start + '–' + value.node.end)
  } else if (value.file) {
    lines.push(value.file + ':' + value.line)
  }
  if (value.message) lines.push(value.message)
  if (value.candidates?.length) lines.push(...value.candidates.map(candidate => '• ' + candidate))
  for (const decision of value.decisions) {
    lines.push('• ' + decision.content)
    if (decision.reason && decision.reason !== decision.content) lines.push('  ' + decision.reason)
    if (decision.alternatives.length) {
      lines.push('  ' + t('考虑过的方案', 'Alternatives considered') + ' · ' + decision.alternatives.join(' | '))
    }
    const source = [decision.source, decision.sourceRef, decision.status, decision.date].filter(Boolean).join(' · ')
    if (source) lines.push('  ' + t('来源', 'Source') + ' · ' + source)
  }
  return [{ type: 'text', text: lines.filter(Boolean).join('\n') }]
}

async function query(cli, location, options) {
  const output = await runCodeGraph(cli, ['why', '--json', '--root', options.cwd, '--', location], {
    ...options, env: { CODEGRAPH_LANG: 'en' },
  }, true)
  try {
    return JSON.parse(output)
  } catch {
    throw new Error(text(options.language, 'CodeGraph 返回了无法读取的查询结果。请确认 CLI 版本。',
      'CodeGraph returned an unreadable query result. Check the CLI version.'))
  }
}

export function apply(ctx, config = {}) {
  const defineTool = resolveDefineTool()
  const runOperation = createOperations(ctx)
  const configured = config.cliPath?.trim()
  const timeout = config.timeoutMs > 0 ? config.timeoutMs : 120000
  const autoIndex = config.autoIndex !== false
  const locale = args => languageOf(args.language || (config.language === 'auto' ? undefined : config.language))
  const currentProject = async (args, exec, language) => {
    const root = args.root?.trim()
    const base = !root || !isAbsolute(root)
      ? exec?.agent ? await ctx.workingDirectory.ensure(exec.agent, exec.signal) : process.cwd()
      : process.cwd()
    return projectAt(base, root, exec?.signal, language)
  }

  async function requireCli(exec, language, toolName) {
    const cli = await findCli(configured, exec?.signal)
    if (cli?.compatible) return cli

    return runOperation('runtime', text(language, '安装 CodeGraph', 'Install CodeGraph'), exec, async (signal, progress) => {
      const ready = await findCli(configured, signal)
      if (ready?.compatible) return ready
      const approval = ctx.get?.('approval')
      if (!exec?.agent || !approval) {
        throw new Error(text(language, '需要 CodeGraph 0.4.0 或更新的 0.x 版本。请在支持确认操作的编程会话中重新提问，或在插件设置中填写 cliPath。',
          'CodeGraph 0.4.0 or a newer 0.x release is required. Retry in a coding session with approvals, or configure cliPath.'))
      }
      progress(text(language, '正在等待安装确认', 'Waiting for installation approval'))
      const displayReason = {
        zh: '下载 CodeGraph 0.4.0 及其依赖，安装到 DSH 插件专用环境，供此后查询使用。',
        en: 'Download CodeGraph 0.4.0 and its dependencies into an isolated DSH plugin environment.',
      }
      const outcome = await approval.request({ agent: exec.agent, toolName, callId: exec.callId,
        reason: displayReason.en, displayReason, signal })
      signal.throwIfAborted()
      if (outcome !== 'allowed-once') {
        throw new Error(text(language, '安装未获确认。可重新提问或在插件设置中填写 cliPath。',
          'Installation was not approved. Ask again or configure cliPath in the plugin settings.'))
      }
      return installCli(language, signal, progress)
    })
  }

  async function buildIndex(cli, project, depth, exec, language, mode = 'automatic') {
    let completed
    do {
      completed = await runOperation('index:' + project.root, text(language, '索引项目', 'Index project') + ' · ' + project.root,
        exec, async (signal, progress) => {
          if (mode === 'automatic' && (await indexStatus(project, signal)).status === 'ready') return {}
          return { depth, result: await indexProject(cli, project, depth, { language, timeout, signal }, progress) }
        })
    } while (mode === 'manual' && depth !== completed.depth)
    return completed.result
  }

  const why = defineTool({
    name: 'codegraph_why',
    description: 'Find the repository’s recorded reason for a code line or exact symbol. The current project is indexed automatically when needed.',
    parameters: {
      location: { type: 'string', required: true, description: 'A path and line such as src/app.py:42, or an exact symbol name.' },
      root: rootParameter,
      language: languageParameter,
      limit: { type: 'integer', description: 'Maximum number of records (1–10). Defaults to 3.' },
    },
    output: { schema: whySchema, render: whyCard },
    presentCall: args => ({ card: 'generic', title: 'Find the recorded reason', kind: 'read', rawInput: args }),
    async execute(args, exec) {
      const language = locale(args)
      const t = (zh, en) => text(language, zh, en)
      const limit = args.limit ?? 3
      const requested = args.location?.trim()
      if (!requested) throw new Error(t('请输入文件路径和行号，或函数名。', 'Enter a path with a line number or a symbol name.'))
      if (!Number.isInteger(limit) || limit < 1 || limit > 10) throw new Error(t('limit 需为 1 到 10 的整数。', 'limit must be an integer from 1 to 10.'))
      const project = await currentProject(args, exec, language)
      const location = normalizeLocation(requested, project, language)
      const state = await indexStatus(project, exec?.signal)
      const empty = (status, message, rest = {}) => ({ found: false, binding: 'none', decisions: [], language, status, message, ...rest })
      if (state.status !== 'ready' && !autoIndex) {
        return empty(state.status === 'missing' ? 'unindexed' : 'stale',
          t('自动索引已关闭。请让助手为当前项目建立或更新索引。', 'Automatic indexing is off. Ask the agent to index the current project.'))
      }
      const cli = await requireCli(exec, language, 'codegraph_why')
      const options = { language, timeout, cwd: project.root, signal: exec?.signal }
      let indexed = false
      if (state.status !== 'ready') {
        await buildIndex(cli, project, state.depth, exec, language)
        indexed = true
      }
      let payload = await query(cli, location, options)
      const refreshable = async () => payload.stale && !await hasUncommittedSource(project, payload.file, exec?.signal)
      if (autoIndex && !indexed && (/has no indexed graph/i.test(payload.error ?? '') || await refreshable())) {
        await buildIndex(cli, project, state.depth, exec, language, 'refresh')
        payload = await query(cli, location, options)
      }
      if (payload.stale) {
        return empty('stale', project.gitRoot
          ? t('当前源码与索引不一致。保存并提交改动后再查，即可更新索引。',
            'The source differs from the index. Save and commit the changes, then ask again to update the index.')
          : t('当前源码与索引不一致。保存文件后重试。', 'The source differs from the index. Save the file and retry.'),
        { file: payload.file, line: payload.line })
      }
      if (Array.isArray(payload.candidates) && payload.candidates.length) {
        return empty('ambiguous', t('找到了多个同名定义，选择文件和行号后再查。',
          'Several definitions have that name. Choose a file and line to continue.'), { candidates: payload.candidates })
      }
      if (payload.error) {
        if (/has no indexed graph/i.test(payload.error)) {
          return empty('unindexed', t('当前项目没有可用的索引。请检查项目目录后重试。',
            'No usable project index was found. Verify the project directory and retry.'))
        }
        throw new Error(t('无法定位代码。请核对文件路径、行号或函数名。', 'Could not resolve the location. Check the path, line or symbol.')
          + '\n' + payload.error)
      }

      const direct = Array.isArray(payload.decisions) ? payload.decisions : []
      const related = Array.isArray(payload.related) ? payload.related : []
      const decisions = (direct.length ? direct : related).slice(0, limit).map(summarizeDecision)
      const node = payload.node
      return {
        found: decisions.length > 0,
        binding: payload.binding ?? 'none',
        status: direct.length ? 'direct' : related.length ? 'related' : 'none',
        language,
        file: payload.file,
        line: payload.line,
        ...(node && { node: {
          name: node.name, kind: node.kind, file: node.file_path, start: node.line_start, end: node.line_end,
        } }),
        decisions,
        ...(!decisions.length && { message: t('索引中没有找到这处代码的决策理由。', 'The index contains no decision for this location.') }),
      }
    },
  })

  const index = defineTool({
    name: 'codegraph_index',
    description: 'Build or refresh the local index of the current project.',
    parameters: {
      root: rootParameter,
      language: languageParameter,
      depth: { type: 'integer', description: 'Commit history depth. Defaults to 50.' },
    },
    output: {
      schema: object({ nodes: integer(), edges: integer(), decisions: integer(), database: string(), language: string() }),
      render: (_args, value) => [{
        type: 'text',
        text: text(value.language, '索引已完成', 'Index ready') + ' · ' + value.decisions
          + text(value.language, ' 条决策记录', ' decision records') + '\n' + value.database,
      }],
    },
    presentCall: args => ({ card: 'generic', title: 'Index project', kind: 'other', rawInput: args }),
    async execute(args, exec) {
      const language = locale(args)
      const depth = args.depth ?? 50
      if (!Number.isInteger(depth) || depth < 1) throw new Error(text(language, '索引深度必须是正整数。', 'Depth must be a positive integer.'))
      const project = await currentProject(args, exec, language)
      const cli = await requireCli(exec, language, 'codegraph_index')
      return { ...await buildIndex(cli, project, depth, exec, language, 'manual'), language }
    },
  })

  const status = defineTool({
    name: 'codegraph_status',
    description: 'Check the CLI version and the current project’s index status.',
    parameters: { root: rootParameter, language: languageParameter },
    output: {
      schema: object({ root: string(), database: string(), index: string(), version: string(false),
        depth: integer(false), compatible: bool, autoIndex: bool, language: string() }),
      render: (_args, value) => {
        const t = (zh, en) => text(value.language, zh, en)
        const indexLabels = { ready: t('索引已就绪', 'Index ready'),
          outdated: t('索引需要更新', 'Index needs an update'), missing: t('项目尚未建立索引', 'Project is unindexed') }
        return [{ type: 'text', text: [
          value.compatible ? 'CodeGraph ' + value.version : t('需要安装 CodeGraph 0.4 或更新的 0.x 版本', 'CodeGraph 0.4 or newer 0.x is required'),
          indexLabels[value.index], value.root,
        ].join('\n') }]
      },
    },
    async execute(args, exec) {
      const language = locale(args)
      const project = await currentProject(args, exec, language)
      const result = await indexStatus(project, exec?.signal)
      const cli = await findCli(configured, exec?.signal)
      return { root: project.root, database: project.database, index: result.status, compatible: cli?.compatible ?? false,
        ...(cli && { version: cli.version }), ...(result.depth && { depth: result.depth }), autoIndex, language }
    },
  })

  for (const tool of [why, index, status]) {
    ctx.effect(() => ctx.tools.register(tool), 'codegraph: ' + tool.name)
  }
  ctx.effect(() => ctx.systemPrompt.section({
    name: 'codegraph:why-hint',
    order: 2200,
    text: 'When the user asks why code or a design choice exists, locate its file and line or exact symbol in the current '
      + 'project, then call codegraph_why in the user’s language. For a code snippet check for an exact occurrence in '
      + 'the project. For a design question use the relevant code or look for a matching ADR in the repository. '
      + 'When several definitions or matching locations are plausible, show the candidates and ask the user to select. '
      + 'Use the recorded reason, alternatives and source. Label related context and explain stale or unindexed results. '
      + 'Report status "none" as no recorded rationale (found:false). Do not invent a reason. '
      + 'The tool prepares the index automatically. Use codegraph_index when the user requests an index or asks to update '
      + 'one with auto-index disabled. A declined install or cancelled query requires a fresh user request to retry.',
  }), 'codegraph: why-hint')
  try {
    appendFileSync(join(tmpdir(), 'codegraph-plugin-load.log'), new Date().toISOString()
      + ' registered codegraph_why, codegraph_index, codegraph_status\n')
  } catch {
    // Diagnostics cannot block activation.
  }
}
