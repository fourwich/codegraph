# CodeGraph for DeepSeek Harness

A DSH plugin that puts “why is this line written this way?” where you already are.

`git blame` tells you **who** changed a line. CodeGraph tells you **why** the line is
written that way — from the record the project itself wrote down: an ADR, a changelog
entry, or a commit body that states a reason or a rejected alternative.

## What it adds

| Piece | Where | What it does |
|---|---|---|
| `codegraph_index` tool | Agent tool registry | Indexes a repository: parses the code with tree-sitter, walks its git history, writes `<root>/.codegraph/graph.db`. |
| `codegraph_why` tool | Agent tool registry | Given `path:line` or an exact symbol name, returns the decision bound to that line, or the nearby records governing the file / commit / directory when nothing is bound to the exact line. |
| `codegraph:why-hint` prompt section | System prompt (order 2200, with the other code-intelligence guidance) | Tells the agent when to reach for `codegraph_why` instead of guessing, and to report “no record” honestly. |
| **Why?** button | Chat code fences (`conversation.chat.markdown.fence`, HOC layer at order 1000) | Copies a ready-to-send question with the fenced code and a pointer to `codegraph_why` to the clipboard. Click, then paste into the composer. |

The **Why?** button is withheld while a fence is still streaming, and is not added to
`math`, `diff`, or `patch` fences or to empty fences. It uses only live `--dsw-alias-*`
theme tokens and follows the active DSH locale (English / Chinese), with English
fallback when no locale service is present.

It replaces the older right-click menu and `/why` composer entry from v1.1, which were
removed upstream before this release; the README is no longer describing those.

## Requirements

- DeepSeek Harness **0.3.0-rc.3 or newer within 0.3.x** (`engines.dsh: ^0.3.0-rc.3`).
- The [codegraph](https://pypi.org/project/codegraphx/) CLI:

```bash
pip install codegraphx
```

The CLI must be on `PATH`, or set `cliPath` in the plugin's configuration to its full
path. This checkout ships a working configuration pointing at
`D:/CodeGraph/.venv/Scripts/codegraph.exe` (CLI v0.2.2).

## Usage

The agent indexes once per repository, then asks per line:

```
> why does storage.py:200 open a SQLite connection here?

codegraph_index { root: "D:/repo" }
codegraph_why   { location: "src/codegraph/storage.py:200" }
codegraph_why   { location: "replace_graph_rows" }
```

A card looks like this:

```
function replace_graph_rows — src/codegraph/storage.py:192-210
1. Use SQLite (stdlib `sqlite3`) as the store under `.codegraph/graph.db`.
   reason: CodeGraph needs a local store for CodeNodes and Edges during the MVP. ...
   rejected: Dgraph first (rejected for MVP: requires Docker and ops setup). | In-memory only (...)
   source: adr · ADR 001-use-sqlite-default · accepted · 2026-10-03
```

`codegraph_why` parameters:

| Name | Required | Meaning |
|---|---|---|
| `location` | yes | `path:line` (absolute or relative to the repository root), or an exact symbol name. |
| `root` | no | Repository root to search. Defaults to the **Session working directory** (`workingDirectory.ensure(agent)`), so a Session opened on another project queries that project without extra arguments. |

When the exact line has no bound record, the CLI falls back to file / commit / directory
records; the tool labels those as nearby context in its rendered text and keeps the
CLI's `binding` value (`file`, `commit`, `dir`, `none`). An unindexed repository and an
unknown location are reported as errors that name the fix, never as invented records.

`codegraph_index` parameters:

| Name | Required | Meaning |
|---|---|---|
| `root` | yes | Repository root to index. Relative paths resolve against the Session working directory. |
| `depth` | no | How many commits of history to read. Defaults to `50` here; the CLI default is `100`. |

## Installation (DSH 0.3)

Let the plugin manager install the directory; do not hand-edit the profile:

```
plugin_manager install_bundle  D:\CodeGraph\dsh-plugin
```

That produced a `link:` dependency in the profile
(`"dsh-codegraph": "link:D:/CodeGraph/dsh-plugin"`), so this checkout is the live plugin
source. A bundle row `include:dsh-codegraph` is inserted from the package's own
`cordis.patch.yml`:

```yaml
- insert:
    - id: dsh-codegraph
      name: 'dsh-codegraph'
      config:
        cliPath: 'D:/CodeGraph/.venv/Scripts/codegraph.exe'
        timeoutMs: 120000
```

Configuration (validated by schemastery, defaults shown):

| Key | Default | Meaning |
|---|---|---|
| `cliPath` | `codegraph` | Executable name or absolute path of the CLI. |
| `timeoutMs` | `120000` | How long one CLI call may run before it is killed. |

### Dependencies

`index.js` imports `@deepseek-ai/schemastery` for the config schema. Because pnpm links
this directory rather than copying it, the dependency is installed here:

```powershell
cd D:\CodeGraph\dsh-plugin
node <pnpm>\bin\pnpm.cjs install --ignore-scripts
```

`pnpm-lock.yaml` pins `@deepseek-ai/schemastery@3.19.0` (plus `cosmokit` and
`@standard-schema/spec`). If `node_modules` is removed, run the command above again
before reloading the plugin. Everything else — `@deepseek-ai/dsh-tools`,
`defineTool`, the tool registry, system prompt, working directory, and the client's
React/slots/locale services — is provided by the running Harness and resolved at
runtime; nothing else is bundled.

## How it works on DSH 0.3

**Host (`index.js`, ESM).**

- `inject = ['tools', 'systemPrompt', 'workingDirectory']`; `apply(ctx, config)` is
  synchronous.
- `defineTool` is resolved synchronously from the running installation through
  `DSH_INSTALL_DIR` (falling back to the host's `@deepseek-ai/dsh-tools`), so the tool
  contract always matches the host version. Each tool declares a strict JSON-Schema
  output plus a `render(args, value)` function, and a `presentCall` for the generic
  card (`read` for why, `other` for index).
- Tools are registered once, from the plugin's own fiber. In DSH 0.3 `agent.ctx` is
  already scoped to its agent, and unscoped registrations reach every Agent whose native
  root inherits them. The v1.1 double registration (`createScope(agent.ctx, agent)` on
  `agent/created`) is gone: it was written for the pre-0.3 unscoped `agent.ctx`, and
  duplicate names in one scope are ambiguous. A preset that installs an explicit
  `allow` list (the shipped `chat` preset admits only `web_search`/`web_fetch`) keeps
  its own restriction; the plugin does not override a deployment's tool policy.
- Every registration goes through `ctx.effect`, so HMR unload/reload removes both tools
  and the prompt section cleanly.
- CLI calls pass `exec.signal` for cancellation, `maxBuffer` 8 MiB, `windowsHide`, and a
  timeout. Exit code `1` from `why` means “no record” and is parsed as an empty answer;
  other non-zero exits surface stderr.

**Client (`client.js`, classic script wrapped in `window.__ModuleLoader__.load`).**

- `dsh.client: { platform: 'web' }`, exports `./client`. The module declares
  `inject = ['slots', 'locale']` and `apply(ctx)`.
- Registers the `dsh-codegraph` locale namespace (`en`, `zh`) through `ctx.locale.register`
  inside `ctx.effect`, then adds a `kind: 'hoc'` layer to
  `conversation.chat.markdown.fence` with `locale: 'dsh-codegraph'`, so the host passes
  the bound `t` function as a prop. The layer renders the host's `children` exactly
  once and adds a compact button above the fence.
- React is taken from the shell's module table (`require('react')`, accepting either
  the module itself or its `default` export).

## Verifying an install

The Host appends one line per activation step to `%TEMP%\codegraph-plugin-load.log`:

```
module-evaluated
apply-entered
define-tool-loaded
tool-registered codegraph_why
tool-registered codegraph_index
prompt-section-registered
tools-registered
```

A missing file means the module was never imported — a resolution problem. `apply-entered`
without `tool-registered` means registration threw. On a live profile:

- `cordis_inspect` → `Config.listConfigs { name: "dsh-codegraph" }` should report
  `status: "schema"` (not `"inactive"`).
- `cordis_inspect` → `Tool.listTools` should include `codegraph_why` and `codegraph_index`.
- `cordis_inspect` → client `Slots.listSubTree` for `conversation.chat.markdown.fence`
  should list an active occupant `codegraph.why-fence` at order `1000`.
- `plugin_manager list_bundles` should show `dsh-codegraph` v1.2.0 with no `error`.

If the plugin was installed while its dependency was still missing, the manager reports
the entry as failed; install dependencies in the plugin directory and call
`plugin_manager set_plugin { target: "include:dsh-codegraph", enabled: true }` to
reconcile and activate it.

## Tests

```powershell
# Client: loads the bundle the way the browser does and drives the fence layer.
node dsh-plugin/test-client.mjs

# Host: uses the running DSH's own defineTool and the real codegraph CLI.
$env:ELECTRON_RUN_AS_NODE = '1'
& $env:DSH_NODE_EXECUTABLE dsh-plugin/test-host.mjs
```

`test-host.mjs` builds a tiny git repository in `%TEMP%` (a Python file, an ADR,
and one commit whose message states a reason), indexes it through the plugin's
own `codegraph_index` tool, and queries it with `codegraph_why` — so it needs no
pre-existing graph and does not rewrite the workspace's `.codegraph/graph.db`.
Set `CODEGRAPH_CLI` to override the CLI path. On Windows the script clears the
read-only attribute from the fixture's `.git` objects before removing it.

## Honest limitations

- **A record exists only if the project wrote one.** CodeGraph never invents a reason.
  When a project records none, `codegraph_why` returns `found: false`, and the prompt
  tells the agent to say so.
- **Not every line is reachable.** Measured across seven real repositories, 12–40% of
  sampled locations returned a line-level card. A changelog decision links to one
  specific line, not to every line it influenced. The file-level fallback covers part of
  the gap, and the tool labels it as context rather than a line-level decision.
- **Local only.** The tools read a local SQLite file; nothing leaves the machine and no
  network call is made.
- **Indexing reads git history.** A shallow clone carries only recent commits, so older
  decisions will not be found. `depth` controls how far back it reads.
- **A root-level file gets no directory fallback.** The repository root is not a subject
  area, so `why LICENSE:1` reports no record rather than returning every root-level
  decision.
- **The button copies; it does not send.** DSH publishes no slot API to write into the
  composer, so the flow is copy → paste → send. The prompt asks the agent to locate the
  code's `path:line` itself, because a rendered fence carries only language and code,
  not its source file.
- **Live reload works, with one caveat.** After the Host reconciled the bundle row, both
  tools and the prompt hint were live in the already-open session, and the client layer
  appeared in the open page without a restart (verified through the registry and a real
  tool call). A page that was never reloaded since the bundle first appeared still
  needs a normal refresh to pick up the client half.

See [docs/DETAIL.md](docs/DETAIL.md) for the tool contract, and
[the project page](https://fourwich.github.io/codegraph/) for the measured numbers on
real repositories.
