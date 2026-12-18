# codegraph why

Show the decision provenance card for a source line.

```bash
codegraph why <file>:<line> [--json] [--explain]
codegraph why <symbol> [--root <path>]
```

## Example

```bash
codegraph why insert_nodes --explain
codegraph why src/codegraph/storage.py:250 --json
```

## Output fields

Location, Decision, Reason, Alternatives, Source, Status, Constraints, Confidence.

The default answer uses links to the symbol version or its lineage. When the
index has only file, commit, or directory context, the CLI displays it separately
and exits with code 1. An ambiguous symbol lists candidate locations so you can
choose a specific path and line.


For current queries, CodeGraph checks the file against the indexed snapshot.
If it changed, the CLI returns exit code 1 and the JSON response adds
`stale: true`. Git indexes use committed source, so commit saved edits first
and run `codegraph index` again. Historical Web queries still describe the
selected snapshot.
