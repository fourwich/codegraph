# Benchmarks

Real-repo attempts first, then a synthetic scale test. Numbers come from
`codegraph index` and in-process SQLite queries on this machine.

## Historical measurements on public projects

| Project | Clone | Index | Nodes | Edges | Decisions | Notes |
|---|---|---|---|---|---|---|
| sindresorhus/got | depth 300 | 200 commits / 74.9s | 19142 | 53716 | **37** (of 237 records) | TypeScript; conventional commits with rationale carry real decisions |
| pallets/flask | depth 300 | 200 commits / 36.5s | 7546 | 16557 | **54** (of 229 records) | Python; its `CHANGES.rst` only became readable after rst changelog support |
| spf13/cobra | depth 300 | 200 commits / 37.6s | 5218 | 16259 | **20** (of 221 records) | Go; its `Command` type carries 62 methods, which checks the Go receiver hierarchy on a real repository |
| google/gson | depth 300 | 200 commits / 37.6s | 8439 | 61905 | **33** (of 225 records) | Java; the largest edge count measured, and javadoc comments carry 10 of its decisions |
| BurntSushi/ripgrep | depth 300 | 200 commits / 49.2s | 20883 | 90380 | **33** (of 232 records) | Rust; exercises the sixth parser, and the indexed graph contained 90,380 edges |
| fmtlib/fmt | depth 300 | 200 commits / 51.7s | 24899 | 104335 | **55** (of 248 records) | C++; the first measured project for that parser, and the largest edge count after de-duplication |
| expressjs/express | depth 200 | 200 commits / ~60s | 5920 | 1124 | **22** (of 242 records) | After the 2026 correctness + precision pass; see [case study](case-study.md) |
| vitejs/vite | depth 300 | timeout | — | — | — | clone timed out |
| fastapi/fastapi | depth 120 | timeout | — | — | — | clone timed out |

Node and edge counts depend on **both** `--depth` and how many commits the
repository has: the window slides as commits are added, and dropping one early
bulk commit can remove hundreds of node versions. Compare two runs only when
both numbers match. The `got` row was re-measured after the 2026 pass; the
previously published "17208 nodes / 43380 edges / 14 decisions" came from before
the decision tier model and before call edges resolved across files, which is why
the measured decision count increased after those changes.

Express numbers from the 2026 pass: **5920 nodes / 1124 edges / 242 records**, of
which **22 are decisions** and 220 are history events. The earlier
"7027 nodes / 1180 edges / 174 decisions" was measured before duplicate node
versions and dangling edges were removed, and before commit subjects stopped
counting as decisions. The edge count then rose to 2409 because call edges had
been resolving only inside a single file, and fell to 1460 once a call
started preferring the callee defined in its own file instead of fanning out to
every same-named symbol in the repository; the final 1124 comes from collapsing
identical `(from, to, kind)` rows, which a call site used to duplicate once per
occurrence. The decision count rose from 5 to 22
when changelog discovery became case-insensitive: Express ships `History.md`, and
its release notes state reasons ("because …", "instead of …"), so those lines are
read instead of ignored.

`Decisions` counts only records that state a reason or a rejected alternative.
Re-measure any repository with:

```bash
python scripts/eval_decision_precision.py <repo> --depth 200
```

Note: Express uses a commit message style that predates conventional commits, so fewer decisions are extracted than in newer projects. The structural index (nodes/edges) is complete.

## Reproducing current index performance

Run `python benchmarks/bench_index.py --files 1000` to get JSON with fixed
fixture revision IDs and timings for cold, unchanged, and edited Git indexes.

## Historical synthetic measurement

- 1000 Python files (5 functions each)
- 500 TypeScript files (5 exported functions each)
- 100 ADR markdown files
- 1 git commit (working-tree parse path)

### Index performance

| Metric | Value |
|---|---|
| Total time | **11.9 s** |
| Commits walked | 1 |
| Nodes | 7500 |
| Edges | 0 (no inter-function calls in the fixture) |
| Decisions | 102 (100 ADR + 2 from commit text) — measured before the tier model |

### Query performance (in-process, 50 runs)

| Query | P50 | P95 | P99 |
|---|---|---|---|
| `why` (find_node_at_line) | 0.35 ms | 0.46 ms | 0.54 ms |
| `graph --at` (query_nodes_at) | 0.42 ms | 0.59 ms | 0.62 ms |
| `conflicts` (detect_all on 102 decisions) | 143 ms | 165 ms | 165 ms |

CLI wall-clock for a single `why` / `graph` / `conflicts` invocation is ~400 ms,
almost entirely Python + Typer process startup.

### Memory

Peak tracemalloc during the query loop: **~0.2 MB** (graph already on disk).
Full index RSS was not sampled separately; wall time 11.9s for 1500 source files.

Hardware: Windows 11, Python 3.12 (`.venv`), local SSD.

## Reproduce

```bash
# synthetic generator used for this run
.venv\Scripts\python.exe submission/video_work/bench_synth.py

# decision precision on any repository
.venv\Scripts\python.exe scripts/eval_decision_precision.py <repo> --depth 200
```

