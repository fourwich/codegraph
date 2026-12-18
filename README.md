# CodeGraph

<p align="right">
  <b>English</b> · <a href="README.zh-CN.md">简体中文</a>
</p>

[![PyPI](https://img.shields.io/pypi/v/codegraphx)](https://pypi.org/project/codegraphx/)
[![CI](https://github.com/fourwich/codegraph/actions/workflows/ci.yml/badge.svg)](https://github.com/fourwich/codegraph/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
[![MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

**Find the design decision behind a line of code.** Give CodeGraph a file and line number or a symbol. It searches commit messages, architecture decision records (ADRs), and changelogs for the recorded reason and points you back to the source. The index lives on your machine in SQLite.

[Watch the 60-second demo](https://fourwich.github.io/codegraph/demo.html) · [Read the docs](https://fourwich.github.io/codegraph/docs/) · [Download CodeGraph 0.4.0](https://github.com/fourwich/codegraph/releases/tag/v0.4.0)

## Quick start

Use Python 3.10+ and Git. Install the stable version from PyPI. The package is called `codegraphx`, and the command it installs is `codegraph`.

```bash
python -m pip install codegraphx
```

From your repository, build the index and replace `src/app.py:42` with a location in your code.

```bash
codegraph index .
codegraph why src/app.py:42
```

The base CLI runs locally without an API key. It stores the index in `.codegraph/graph.db`. Repositories that rarely record design reasons may return few matches.

### Try a query with a known answer

This example installs CodeGraph 0.4.0 from GitHub, indexes its own source, and asks why its storage code uses SQLite.

```bash
python -m pip install https://github.com/fourwich/codegraph/releases/download/v0.4.0/codegraphx-0.4.0-py3-none-any.whl
git clone --depth 1 --branch v0.4.0 https://github.com/fourwich/codegraph.git
cd codegraph
codegraph index .
codegraph why insert_nodes --explain
```

The result should include **ADR-001**, which chooses SQLite so developers can use the project without running a database server. That record declares which file it governs. [Read ADR-001](docs/adr/001-use-sqlite-default.md)

<details>
<summary>Terminal captures from CodeGraph</summary>

![Real output of codegraph why insert_nodes](docs/assets/why.svg)

[Build an index](docs/assets/index.svg) · [Read the decision timeline](docs/assets/decisions.svg) · [Inspect a conflict report](docs/assets/conflicts.svg)

</details>

## What counts as evidence

CodeGraph groups results by how they were found. A decision linked to the symbol is direct evidence. File, commit, and directory matches appear as related context. Routine changes are history records and can be included with `--include-events`. When the index has no matching rationale, `why` says so.

You can link your own ADR to the code it governs by adding a declaration to the Markdown file.

```markdown
<!-- governs: src/codegraph/storage.py -->
```

On the published Express.js case study, CodeGraph classified 22 of 242 indexed records as decisions. Coverage depends on how often the project records why a change was made and how precisely those notes identify code. [Express.js case study](docs/case-study.md) · [Extraction methodology and limitations](docs/extraction-recall.md)

## Command reference

Commands below use example paths and dates. Run `codegraph --help` to see all 9 CLI commands and their options.

| Command | What it does |
|---|---|
| `codegraph index . --depth 100` | Build or refresh the local index |
| `codegraph why src/app.py:42 --json` | Query a source line as structured JSON |
| `codegraph graph --at 2026-09-23 --scope src` | Inspect code structure on a local calendar date |
| `codegraph decisions --timeline` | Read the decisions in chronological order |
| `codegraph diff 2026-09-23 2026-09-24` | Compare the decision records between two refs or dates |
| `codegraph conflicts --scope src` | Review potentially conflicting decisions |
| `codegraph export --for-ai --scope src` | Write a Markdown context pack for a coding assistant |
| `codegraph serve` | Open the local graph viewer with the `serve` extra |
| `codegraph install-skills --list` | List skill installation targets |

You can query a bare symbol name such as `insert_nodes`. From outside the indexed repository, add `--root /path/to/repo`. Set `CODEGRAPH_LANG=zh` for Chinese CLI output. [JSON output contract](docs/json-contract.md)

## Integrations

| Integration | Setup |
|---|---|
| **Local graph viewer** | Install `codegraphx[serve]`, then run `codegraph serve` from the repository. CodeGraph 0.4.0 bundles the viewer's frontend assets for offline use. |
| **VS Code** | Install the VSIX from the [0.4.0 release](https://github.com/fourwich/codegraph/releases/tag/v0.4.0) using **Extensions: Install from VSIX** and make the 0.4.0 CLI available on PATH. Choose **CodeGraph: Show decision** on a line of code. |
| **DeepSeek Harness** | Install the DSH plugin to ask about code in your coding session or from a chat code block. The plugin prepares the project index on the first query. [DSH plugin guide](dsh-plugin/README.md) |
| **MCP** | Install CodeGraph with the MCP extra, then configure `codegraph-mcp --root /path/to/repo` as a stdio server. [MCP setup guide](docs-site/integrations/mcp.md) |
| **Coding assistant skill** | Run `codegraph install-skills` or `npx skills add fourwich/codegraph`. The skill explains when to query the index and how to interpret a result. [Skill source](skills/codegraph-why/) |
| **Ollama** | Install `codegraphx[llm]` and run `codegraph index . --use-llm` with a local Ollama server to opt into model-assisted extraction. |

## Supported languages

| Language | File extensions |
|---|---|
| TypeScript | `.ts`, `.tsx` |
| JavaScript | `.js`, `.mjs`, `.cjs` |
| Python | `.py` |
| Java | `.java` |
| Go | `.go` |
| Rust | `.rs` |
| C++ | `.cpp`, `.cc`, `.cxx`, `.hpp`, `.hh`, `.hxx`, `.h` |

CodeGraph is in alpha and supports 7 languages. CodeGraph indexes committed source along Git's first-parent history. It also reads local ADRs and changelogs. [Architecture](docs/architecture.md) · [Benchmarks](docs/benchmarks.md) · [Project decisions](docs/adr/)

## Develop and contribute

From a clone of the repository, install all extras to run the full suite.

```bash
python -m pip install -e ".[dev,serve,llm,mcp]"
python -m pytest -q
```

The full suite reports 358 tests passing and over 80% coverage. Contributions are welcome. [Contributing guide](CONTRIBUTING.md)

The original hackathon submission is preserved for reference. Use the benchmark documentation for the corrected measurements. [Devpost archive](docs/devpost_edit_kit.md)

Built with AI coding assistants for API discovery, debugging, and documentation. Architecture, design decisions, and final code review are my own.

[MIT license](LICENSE)
