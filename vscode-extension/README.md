# CodeGraph for VSCode

Right-click a line → **CodeGraph: Show decision** to see why that line exists.

The panel displays the recorded reason and source for the symbol under the cursor.
When a query yields file, commit, or directory context, the panel labels it as context.
Use **Open source** to read a local ADR or the Git commit.
Index the active workspace folder directly from the panel when a graph is missing.

## Commands

- `CodeGraph: Show decision`
- `CodeGraph: Index workspace`
- `CodeGraph: Open web visualizer`

## Settings

- `codegraph.cliPath` (default `codegraph`)
- `codegraph.autoIndex`

## Develop

```bash
npm install
npm run compile
# F5 in VSCode to launch Extension Development Host
```

Install the VSIX from GitHub Releases when it appears as a release asset.
The extension requires the matching `codegraphx` CLI on PATH. Set
`codegraph.cliPath` in user settings if your environment keeps it elsewhere. The panel reads
`codegraph why --json`; the contract is documented in
[`docs/json-contract.md`](../docs/json-contract.md) and pinned by tests.
