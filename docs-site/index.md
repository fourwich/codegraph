# CodeGraph

Turn code structure, git history, and design decisions into one queryable graph.

::: tip Why?
Ask **why is this line here?** and get a decision card — not just a blame line.
:::

## Features

- tree-sitter parsing across 7 languages — Python, TypeScript, JavaScript, Java, Go, Rust, C++ (each verified on a real repository)
- Real Git time travel (`--at`)
- Decision extraction from commits, ADRs, CHANGELOG
- SQLite default · local SQLite store
- Local Cytoscape visualizer (`codegraph serve`)
- AI context packs (`codegraph export --for-ai`)

## Quick start

```bash
pip install codegraphx
git clone https://github.com/fourwich/codegraph.git
cd codegraph
codegraph index .
codegraph why insert_nodes
codegraph graph --at 2026-09-23 --scope src
```

## Links

- [PyPI](https://pypi.org/project/codegraphx/)
- [GitHub](https://github.com/fourwich/codegraph)
- [Product site](https://fourwich.github.io/codegraph)
