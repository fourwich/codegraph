# codegraph index

Parse sources across Git history and persist the graph.

```bash
codegraph index <path> [--depth N] [--full] [--use-llm] [--json]
```

## Options

- `--depth` — number of first-parent commits to include on a fresh build (default 100)
- `--full` — rebuild using the current branch and depth
- `--use-llm` — optional Ollama extraction when rules miss
- `--json` — machine-readable summary

## Example

```bash
codegraph index . --depth 50
```

A fresh Git index starts with the complete source tree at the oldest selected
commit. Subsequent runs append commits when the stored HEAD is on the same
first-parent chain. Switching to a different history or changing `--depth`
rebuilds the index. Git mode reads committed source and local ADRs and changelogs.
A non-Git directory is scanned from disk each time.
