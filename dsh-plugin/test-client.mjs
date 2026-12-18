/**
 * Load `client.js` the way the browser does, then drive the fence layer.
 *
 * The file is a `window.__ModuleLoader__.load({ id, factory })` call, not an ESM
 * module: the browser hands `require` to a factory so `react` comes from the
 * host rather than from node_modules. Importing it with `import()` would fail,
 * so this provides a `window` with a loader that runs the factory against stubs.
 *
 * Run: node dsh-plugin/test-client.mjs
 */

import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

// A React stand-in that is enough for the wrapper: hooks are inert, but their
// setters are recorded so the click handler's state updates can be observed.
const stateCalls = []
const reactStub = {
  createElement: (type, props, ...children) => ({ type, props, children }),
  useState: (initial) => [
    typeof initial === 'function' ? initial() : initial,
    (value) => stateCalls.push(value),
  ],
  useCallback: (fn) => fn,
  useRef: (initial) => ({ current: initial }),
  useEffect: () => {},
}

const LOADED = new Map()

const loader = {
  load({ id, factory }) {
    const require = (name) => {
      if (name === 'react') return { default: reactStub }
      throw new Error(`unexpected require(${JSON.stringify(name)})`)
    }
    LOADED.set(id, factory(require))
  },
}

const windowStub = { __ModuleLoader__: loader }
globalThis.window = windowStub

const file = fileURLToPath(new URL('./client.js', import.meta.url))
const source = readFileSync(file, 'utf8')
// eslint-disable-next-line no-new-func
new Function('window', source)(windowStub)

let failures = 0
function check(condition, label, detail) {
  if (condition) {
    console.log(`  ok   ${label}`)
  } else {
    failures += 1
    console.error(`  FAIL ${label}${detail === undefined ? '' : ` — ${detail}`}`)
  }
}

console.log('loaded modules:', [...LOADED.keys()].join(', ') || '(none)')
const client = LOADED.get('dsh-codegraph')
if (client === undefined) {
  console.error('FAIL: the module never registered')
  process.exit(1)
}
check(typeof client.apply === 'function', 'exports apply')
check(Array.isArray(client.inject) && client.inject.includes('slots') && client.inject.includes('locale'),
  'inject lists slots and locale', JSON.stringify(client.inject))
check(client.MESSAGES?.zh?.['why.label'] === '为什么这样写？', 'ships zh dictionary')
check(client.MESSAGES?.en?.['why.label'] === 'Why?', 'ships en dictionary')

// --- contributions ---------------------------------------------------------

function makeCtx({ withLocale = true } = {}) {
  const state = { fenceRegs: [], localeRegs: [], cleanups: [], marked: null }
  const drafts = new Map([['session-a', { text: '已有草稿', attachments: ['file-a'] }], ['session-b', { text: '另一会话' }]])
  state.drafts = drafts
  const binding = { sessionId: 'session-a' }
  const scope = { get: () => ({ input: {
    requestDraftInitialization(current, options) {
      if (current !== binding || options.whenDraftExists !== 'append') throw new Error('wrong draft routing')
      drafts.get(current.sessionId).text += '\n' + options.prompt
      return 'applied'
    },
    for: () => ({ focus() { state.focused = true } }),
  } }) }
  const ctx = {
    get(name) {
      if (name === 'sessions') return {
        binding: id => id === binding.sessionId ? binding : undefined,
        scope: id => id === binding.sessionId ? scope : undefined,
      }
    },
    slots: {
      inject: (_name, fn) => {
        fn()
        return () => {}
      },
      register: (desc, component) => {
        state.fenceRegs.push({ desc, component })
        return () => {}
      },
    },
    ...(withLocale
      ? {
          locale: {
            register(ns, dicts) {
              state.localeRegs.push({ ns, dicts })
              return () => {}
            },
          },
        }
      : {}),
    effect(fn, label) {
      const dispose = fn()
      state.cleanups.push({ label, dispose })
      return dispose
    },
  }
  return { ctx, state }
}

const { ctx, state } = makeCtx()
client.apply(ctx)

check(state.localeRegs.length === 1 && state.localeRegs[0].ns === 'dsh-codegraph', 'registers the dsh-codegraph locale namespace')
check(state.localeRegs[0]?.dicts?.zh?.['why.label'] === '为什么这样写？', 'registers zh strings')
check(state.localeRegs[0]?.dicts?.en?.['why.label'] === 'Why?', 'registers en strings')
check(state.fenceRegs.length === 1, 'exactly one fence contribution')
const reg = state.fenceRegs[0]
check(reg?.desc?.name === 'conversation.chat.markdown.fence', 'fence slot name', reg?.desc?.name)
check(reg?.desc?.id === 'codegraph.why-fence', 'fence id', reg?.desc?.id)
check(reg?.desc?.order === 1000, 'fence order 1000', String(reg?.desc?.order))
check(reg?.desc?.locale === 'dsh-codegraph', 'fence locale namespace', String(reg?.desc?.locale))
check(typeof reg?.component === 'function', 'fence component is a function')
check(state.cleanups.some(item => item.label === 'codegraph: locale dictionaries'), 'locale registration is owned by ctx.effect')

const t = key => client.MESSAGES.zh[key] ?? key
const leaf = { type: 'pre', text: 'def greet():\n    return 1' }

// Normal final fence: wrapper with a button plus the untouched host content.
const tree = reg.component({ code: 'def greet():\n    return 1', lang: 'python', streaming: false, children: leaf, t })
check(tree?.type === 'div', 'wrapper renders a div')
check(tree?.props?.['data-codegraph-why'] === 'fence', 'wrapper carries data marker')
check(tree?.children?.length === 2, 'wrapper has button and child')
const button = tree?.children?.[0]
check(button?.type === 'button', 'first child is the button')
check(button?.children?.[0] === '为什么这样写？', 'button label localized through t', button?.children?.[0])
check(button?.props?.title === '将关于这段代码的问题加入输入框', 'button title localized')
check(tree?.children?.[1] === leaf, 'host fence content is rendered unchanged as the child')

// Streaming fence: button withheld until the text is final.
const streamingTree = reg.component({ code: 'def greet():', lang: 'python', streaming: true, children: leaf, t })
check(streamingTree === leaf, 'streaming fence returns children untouched')

// Non-source fences keep their native rendering.
for (const lang of ['diff', 'patch', 'math']) {
  const other = reg.component({ code: 'x', lang, streaming: false, children: leaf, t })
  check(other === leaf, `${lang} fence returns children untouched`)
}

// Empty or whitespace-only code has nothing to ask about.
check(reg.component({ code: '', lang: 'python', streaming: false, children: leaf, t }) === leaf, 'empty fence returns children untouched')
check(reg.component({ code: '   \n ', lang: '', streaming: false, children: leaf, t }) === leaf, 'whitespace fence returns children untouched')

// Questions use the UI language, include a source hint, and preserve nested Markdown.
const ticks = String.fromCharCode(96)
const question = client.whyQuestion('const demo = "' + ticks.repeat(3) + '"', 'js', t, 'src/app.js:42')
check(question.startsWith('这段代码为什么这样写？'), 'question uses the current locale')
check(question.includes('src/app.js:42'), 'question keeps an available source hint')
check(question.includes(ticks.repeat(4) + 'js'), 'embedded Markdown cannot end the generated fence')

// Click: copies and reports success through localized state.
const writes = []
let copied = null
Object.defineProperty(globalThis, 'navigator', {
  configurable: true,
  value: { clipboard: { writeText: async (text) => { writes.push(text) } } },
})
const realSetTimeout = globalThis.setTimeout
const realClearTimeout = globalThis.clearTimeout
const timers = []
globalThis.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length }
globalThis.clearTimeout = () => {}

const event = { preventDefault() { copied = 'prevented' }, stopPropagation() { copied = 'stopped' } }
await button.props.onClick(event)
check(copied === 'stopped', 'click prevents default and stops propagation')
check(writes.length === 1 && writes[0].includes('请在当前项目里找到对应位置'), 'click writes the question to the clipboard')
check(stateCalls.at(-1) === '已复制 — 粘贴到输入框发送', 'success notice shown', stateCalls.at(-1))
check(timers.length === 1 && timers[0].ms === 4000, 'notice clears after 4 seconds')

// On a live session, use its draft service and keep the task unsent.
const sessionTree = reg.component({ code: 'x = 1', lang: 'python', sessionId: 'session-a', children: leaf, t })
await sessionTree.children[0].props.onClick(event)
check(state.drafts.get('session-a').text.startsWith('已有草稿\n这段代码为什么这样写？'), 'appends to the current draft')
check(state.drafts.get('session-a').attachments[0] === 'file-a', 'preserves attachments')
check(state.drafts.get('session-b').text === '另一会话', 'does not edit another session')
check(writes.length === 1 && state.focused, 'focuses the draft without copying')
check(stateCalls.at(-1) === '已加入草稿', 'draft status is localized')

// Failure path: notice explains how to recover manually.
Object.defineProperty(globalThis, 'navigator', {
  configurable: true,
  value: { clipboard: { writeText: async () => { throw new Error('denied') } } },
})
await button.props.onClick(event)
check(stateCalls.at(-1) === '复制失败 — 手动选中代码 Ctrl+C', 'failure notice shown', stateCalls.at(-1))

globalThis.setTimeout = realSetTimeout
globalThis.clearTimeout = realClearTimeout

// Degraded host: no locale service. The button still works with English text.
const degraded = makeCtx({ withLocale: false })
client.apply(degraded.ctx)
check(degraded.state.localeRegs.length === 0, 'no locale service: nothing registered there')
check(degraded.state.fenceRegs.length === 1, 'no locale service: fence layer still registered')
check(degraded.state.fenceRegs[0].desc.locale === undefined, 'no locale service: no locale namespace claimed')
const degradedTree = degraded.state.fenceRegs[0].component({ code: 'x = 1', lang: 'python', streaming: false, children: leaf })
check(degradedTree?.children?.[0]?.children?.[0] === 'Why?', 'no locale service: English fallback label')

// Host without slots: apply returns without throwing.
try {
  client.apply({ locale: undefined, slots: undefined })
  check(true, 'minimal ctx without slots/locale does not throw')
} catch (error) {
  check(false, 'minimal ctx without slots/locale does not throw', error.message)
}

if (failures > 0) {
  console.error(`\n${failures} check(s) failed`)
  process.exit(1)
}
console.log('\nOK: the client bundle loads and the fence layer behaves as specified.')
