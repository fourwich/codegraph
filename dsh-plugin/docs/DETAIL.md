# CodeGraph plugin — details

`git blame` tells you **who** changed a line. CodeGraph tells you **why** the line is
written that way — from the record the project itself wrote down: an ADR, a changelog
entry, or a commit body that states a reason or a rejected alternative.

This plugin gives the agent two tools over the [codegraph](https://pypi.org/project/codegraphx/)
CLI, a prompt hint, and a **Why?** button on chat code fences. It targets DeepSeek
Harness `0.3.0-rc.3` and later `0.3.x` releases.

## Tools

| Tool | What it answers |
|---|---|
| `codegraph_index` | Index a repository: parse the code, walk its git history, store the graph in `<root>/.codegraph/graph.db`. |
| `codegraph_why` | Given `path:line` or an exact symbol name, return the decision card bound to that line, or the nearby decisions that govern the file / commit / directory when nothing is bound to the exact line. |

### `codegraph_why`

Input:

- `location` (required): `path:line`, absolute or relative to the repository root, or an
  exact symbol name such as `replace_graph_rows`.
- `root` (optional): repository root. Defaults to the Session working directory from
  DSH's `workingDirectory` service, so each conversation queries the project it is open
  on. Relative `root` values resolve against that directory.

Output (strict schema, consumed by `output.render`):

- `found`: boolean — `true` only when at least one decision record was returned.
- `binding`: the CLI's binding strength. `line` means the record is bound to the exact
  line; `file`, `commit`, or `dir` mean the returned records are nearby context only;
  `none` means nothing was found.
- `node` (optional): enclosing `{ name, kind, file, start, end }` for the queried line
  or symbol.
- `decisions`: up to five records, each `{ content, reason, alternatives[], status,
  source, sourceRef, date, tier }`. Line-bound decisions come from `decisions`; the
  fallback context comes from the CLI's `related` list.

Rendering:

```
function replace_graph_rows — src/codegraph/storage.py:192-210
1. Use SQLite (stdlib `sqlite3`) as the store under `.codegraph/graph.db`.
   reason: CodeGraph needs a local store for CodeNodes and Edges during the MVP. ...
   rejected: Dgraph first (rejected for MVP: requires Docker and ops setup). | In-memory only (...)
   source: adr · ADR 001-use-sqlite-default · accepted · 2026-10-03
```

For `binding` in `file` / `dir` / `commit` the render starts with “Nothing is bound to
this exact line; these nearby records are context, not a line-level decision”.

Errors are explicit: an unknown location surfaces the CLI diagnostic (including “Did you
mean …” suggestions); a repository with no index produces an error naming
`codegraph_index`; a missing CLI names `cliPath` and `pip install codegraphx`.

### `codegraph_index`

Input:

- `root` (required): repository root; relative paths resolve against the Session working
  directory.
- `depth` (optional integer ≥ 1, default `50`): how many commits of history to read.

Output: `{ nodes, edges, decisions, database }`, where `database` is
`<indexed root>/.codegraph/graph.db`.

## Prompt section

`codegraph:why-hint` is registered at order `2200` (alongside the other
code-intelligence guidance). It tells the agent to call `codegraph_why` when asked why a
line is written a certain way, to report `found:false` instead of inventing a rationale,
to treat `file` / `dir` / `commit` bindings as context, and to run `codegraph_index`
first when the repository has no graph yet.

## Code fence button

The client half adds a `kind: 'hoc'` layer to `conversation.chat.markdown.fence`
(id `codegraph.why-fence`, order `1000`). It receives the host's rendered fence as
`children` and returns it unchanged under a small row containing a **Why?** button
(localized: “为什么这样写？” in Chinese).

- The button is hidden while `streaming` is true, for empty or whitespace-only code, and
  for `math`, `diff`, and `patch` fences.
- Clicking copies a prompt that includes the fenced code and asks the agent to use
  `codegraph_why`, to locate the `path:line` itself (a fence has no file path), and to
  say so when the project recorded nothing. A notice confirms “copied” for four seconds,
  or explains how to copy manually when the clipboard is unavailable.
- Colors come from live theme tokens: `--dsw-alias-border-l1`,
  `--dsw-alias-bg-layer-2`, `--dsw-alias-brand-primary`,
  `--dsw-alias-label-secondary`.
- Strings are registered in the `dsh-codegraph` locale namespace for `en` and `zh`; when
  no locale service exists the component falls back to built-in English text.

## Requirements

- DeepSeek Harness `0.3.0-rc.3` (the plugin declares `engines.dsh: ^0.3.0-rc.3`).
- The CLI installed with `pip install codegraphx`, or `cliPath` pointing at its
  executable. The workspace configuration uses `D:/CodeGraph/.venv/Scripts/codegraph.exe`
  (v0.2.2).

## Configuration

| Key | Default | Meaning |
|---|---|---|
| `cliPath` | `codegraph` | Executable name or absolute path of the CLI. |
| `timeoutMs` | `120000` | How long one CLI call may run before it is killed. |

## Honest limitations

- **A record exists only if the project wrote one.** CodeGraph never invents a reason.
  When a project records none, `codegraph_why` returns `found: false`.
- **Not every line is reachable.** Measured across seven real repositories, 12–40% of
  sampled locations returned a line-level card. A changelog decision links to one
  specific line, not to every line it influenced. The file-level fallback covers part of
  the gap and is labelled as context.
- **Local only.** The tools read a local SQLite file; nothing leaves the machine.
- **Indexing reads git history.** A shallow clone carries only recent commits, so older
  decisions will not be found. `depth` controls how far back it reads.
- **A root-level file gets no directory fallback.** `why LICENSE:1` reports no record
  rather than every root-level decision.
- **The button copies; it does not send.** No slot API exists for writing into the
  composer; the user pastes the copied question.
- **Preset allow-lists are respected.** The shipped `chat` preset admits only
  `web_search` and `web_fetch`; `codegraph_why` is visible to presets that inherit the
  unscoped registrations (the default coding agent and subagents).
