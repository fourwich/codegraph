# Changelog

## 0.4.0

- Show symbol-linked decisions, related records, and routine changes separately in the CLI and Web API.
- Warn when a source edit makes the indexed location stale.
- Preserve symbol and call history during incremental indexing and compare Git refs with their own decision records.
- Bundle the offline graph viewer, add the local MCP server, and ship the VS Code 0.2.1 extension.
- Improve rationale extraction from Chinese text and merged commits, and resolve Python module imports.

## 0.4.0.dev1

- Warn when the current source differs from the index before showing a decision.
- Compare Git refs by ancestry and read the decision documents from each selected tree.
- Keep rationale from merged branch commits as context and resolve Python module imports.
- Recognize common Chinese rationale clauses and locate the MCP index from subdirectories.

## 0.4.0.dev0

- Preserve symbol and call-edge history across incremental indexes.
- Show direct decisions and related context consistently in the CLI and Web API.
- Add provenance details, offline visualization, VS Code source navigation, and a local MCP server.

## 0.2.2

### Fixed

Three defects found by indexing pallets/flask, a repository the author had never read.
On that repository 229 records produced 54 cards that mostly answered "what changed in
3.2" instead of "why is this line here".

- A bare value no longer passes as a rejected alternative. `redirect returns 303 instead
  of 302` produced the alternative `302`, which promoted a changelog line to a decision;
  `302` is the previous value, not a design that was turned down. An identifier, an
  address, a backtick-wrapped token, or a multi-word behaviour still counts.
- A version heading is stripped from the card and returned separately by
  `version_heading()`. Keeping `Version 3.2.0:` in the content made 54 cards read like
  release notes.
- `version_heading()` parses `0.2 (2011-05-06)` and returns the release date, so a
  changelog decision is no longer dated with the moment `index` ran.

On flask: 229 records -> 50 decisions (22%), one card retaining a `Version` prefix, zero
bare-value alternatives. Two tests that asserted the old behaviour were replaced with the
split they should have asserted; that assertion is what let the bug ship.

## 0.2.1

### Fixed

- The project page stated "23 packages" and "8 CLI commands". A fresh install pulls 26
  packages, and the CLI has 9 commands — `install-skills` had shipped without updating any
  of the six places that state the count. Documentation only: the code is what 0.2.0
  shipped.
- `check_materials.py` now verifies the command count against the CLI, so the same drift
  fails the check instead of reaching a reader.

## 0.2.0

### Added

- `codegraph why <symbol>` resolves a symbol name to its definition, so a caller who
  knows the function but not the line can still ask. A name that does not exist lists
  close matches instead of failing silently.
- `--root` names the repository when a symbol is queried from outside it.
- Chinese output: card labels, table headers, status words, help text, and error
  messages are translated. Command names, flag names, and the `binding` tokens stay
  English because a script or editor reads them.
- An optional machine translation of decision text, shown beneath the original and
  marked `机器译`. Project-written records are never presented as this tool's words.
- `[serve]` and `[llm]` extras. The base install no longer pulls a server framework
  or an HTTP client for features most users never run.

### Fixed

- A symbol query returned different answers than a path query for the same line: it
  reported `binding: none` for a line that had a record, because the symbol branch
  never recorded which database it read.
- `install-skills --target cursor` wrote to `~/.cursor/skills`, which is not a directory
  Cursor reads. Cursor uses `.cursor/skills` for project skills and the shared
  `.agents/skills` tree.

### Changed

- The assistant skill is one file installed from a single source, and a test compares
  the committed copy against the package constant so they cannot drift.

## 0.1.0

Initial release.

## Changed
- Index walks real Git history and versions CodeNodes with valid_from / valid_to because time travel must reflect actual commits rather than a static snapshot.
- Decision extraction prefers commit messages, ADRs, and CHANGELOG over bundled samples because provenance should point at real sources.
- A second `index` merges into the stored graph instead of clearing it, so re-running the command no longer destroys Git history.
- Decision records carry a `decision` / `event` tier, and only records that state a reason or a rejected alternative are shown as decisions.
- ADRs and CHANGELOG entries bind to the code they name, so a design rule can be reached from the line it governs.
- A decision that claims more than 10 files or 250 lines keeps only a commit-level binding, so one noisy commit cannot claim thousands of lines.
- Conflict detection matches whole words and requires a shared topic, so unrelated documents in one folder no longer contradict each other.
- `codegraph index --json` writes progress to stderr, so stdout is a single JSON document that editors can parse.
- `codegraph why` accepts an absolute path, which is what an editor hands over for the current file.
- The web API filters by scope instead of widening it: `/api/graph` used to fall back to every decision in the repository when a scope had none, and reported the unscoped count in its stats. A scope now matches on a path boundary (`src` no longer matches `src2`) and a decision is in scope when it was recorded there **or** governs code there, so an ADR bound with `governs:` shows up for the files it governs.
- `/api/timeline` honours its `scope` parameter. It previously ignored it, so the slider ticks came from every file in the graph.
- `/api/why` uses the same resolution as the `codegraph why` command, including the symbol-range lookup, so the UI and the CLI cannot disagree about whether a decision exists for a line.
- `codegraph serve` opens the browser only after the port is bound, instead of before uvicorn starts.
- C++ in-class methods are nodes with the class as their parent, and their calls produce edges. Name resolution walks the declarator chain, so `int Calculator::compute(int)` and `int spin(int n)` inside a class are no longer anonymous, and a prototype (`int helper(int);`) is a function while `int limit = 3;` is not.
- Rust `impl` blocks and Go methods now hang off the type they belong to: `impl Scale for Meter { fn scale }` attaches to `Meter`, and `func (c *Calculator) Add()` attaches to `Calculator`. Previously `impl_item` and `type_declaration` were dead entries in the kind maps.
- Call edges resolve against every symbol live at that commit, not just the file being parsed. The git path previously produced **zero** cross-file `uses` edges while the working-tree path produced them, so the same repository gave two different graphs. Express: 1308 → 3951 `uses` edges, 2515 of them cross-file.
- Git and working-tree parsing now share one edge rule; `ingest_commit` versions all changed files first, then resolves edges.
- A call to a name defined in several files prefers the definition in the caller's own file, and only fans out across files when nothing local matches. `helper()` next to its definition no longer links to every same-named `helper` in the repository: Express edges 2409 → 1460, and the share of cross-file edges pointing at an ambiguous name fell from 21% to 17% on this repository.
- The public materials carry only measured numbers, and the CI suite is green again: 22 lint findings and one real typing bug had kept `ruff` failing since 2026-09-24, so `mypy` and `pytest` never ran in CI.
- Indexing reuses one Git repo handle and caches each commit's parsed diff, because decision binding asked for the same commit once per record: on `got`, 85 records shared 50 commits, and the redundant git calls cost a third of the index time. `got` depth 200: 111s → 75s, identical graph.
- `codegraph why` on a line with no bound record now reports the decisions that govern the whole file, so a line inside a governed module returns that module's ADR instead of "no record". The JSON payload gains a `related` array for the same case.
- Date refs use the local calendar, not UTC: a commit's `git log --date=short` date now resolves with `diff` and `graph --at`. Comparing against the UTC date made every date fail for part of the day east of Greenwich (a commit at 00:30 in UTC+8 is still the previous day in UTC), and `graph --at` placed its cut-off eight hours late. Both are covered by timezone tests that do not depend on the machine clock.
- Changelogs are read from `CHANGELOG`, `CHANGES`, `HISTORY` and `NEWS` files in both markdown and reStructuredText, and every bullet is a candidate instead of only a `## Changed` section. The tier classifier keeps the ones with a rationale, so this raises recall without lowering precision: Flask went from **1 decision to 56** on the same checkout, because a Python project ships `CHANGES.rst` rather than `CHANGELOG.md`.
- `codegraph decisions --timeline` works without `--file`: omitting it lists the decisions of every file, which is the natural first look after indexing. `--file` is now a filter instead of a required argument.
- `codegraph graph` and `codegraph decisions` gained `--json`, joining `why` and `index`. All four decision payloads now come from one serializer, and the shapes are documented in [json-contract.md](docs/json-contract.md) and pinned by tests, so the editor extension has a stable contract instead of whatever the models happen to emit.
- Decision text is polished at extraction time: structural section headings are dropped (`Changed: …`, `🚀 Improvements: …`), sentences are capitalised unless they start with a name (`demo.html`), and clause fragments are no longer stored as decisions (`now bracket the range`, `Same run`, `Update`). A plain commit subject is still kept as a history event — only decisions have to read as a statement.
- Changelog discovery is case-insensitive. Express ships `History.md`; a case-sensitive lookup found it on Windows but not on macOS or Linux, so the same checkout produced different graphs per platform. Reading it took Express from 5 decisions to **22 of 242**, 17 of them bound to a code line.
- Console output is now UTF-8 on a non-UTF-8 console. On Chinese Windows (GBK)
  the middle dot arrived as a Chinese character (· read as 路) in any redirected
  log, and characters GBK cannot encode (•, ✅) raised UnicodeEncodeError
  mid-card. Both came from errors="replace" without reconfiguring the
  encoding; the streams are reconfigured to UTF-8 instead.
- The README shows real screenshots, generated from captured output rather
  than drawn: docs/assets/captures/*.txt hold text produced by an actual
  run, scripts/render_terminal_svg.py embeds it in an SVG, and CI
  re-renders and fails if the images no longer match. Captures use --full
  so the same command does not report a different graph on a cold database.
- Clause tails are trimmed before a record is stored: a sentence split at
  "because" left reasons such as "to avoid errors from version mismatches (e.g."
  hanging inside a parenthesis. Unbalanced brackets and trailing connectors are
  removed without inventing text, and the same cleanup runs on content and
  alternatives -- but never changes an identifier's spelling.
- A fifth measured project, google/gson (Java), closes the ecosystem gap: 8439
  nodes / 78211 edges / 223 records / **29 decisions** (13.0%), 23 of them bound
  to code. Ten of the decisions come from javadoc comments that explain a design
  choice, which is the comment extractor working on a language it had not been
  measured on before.
- Fixed a crash on real repositories: `decision_code_links` is unique on (decision, file, line) and two nodes can share a start line — a class and its first method — which aborted `index` with an `IntegrityError`. Duplicate line links are now collapsed at the write boundary, keeping the first node.
- Prose decisions bind through a backticked symbol name that is **unique** in the graph, even when it is short and lowercase (`redirect`), while a name shared by several files still needs the distinctive spelling. Flask: 6 → 10 of 56 decisions reachable from a code line.
- reStructuredText literals are read as identifiers: a Python changelog writes `` `redirect` `` with two backticks where markdown writes it with one, and only the single form was matched, so most of Flask's nameable decisions were invisible to the binder. The measured effect on binding is small — of its 54 decisions, 32 backticked words are not node names at all (HTTP methods, config keys, prose) — but the ones that do name code now reach it.
- `scripts/sample_why.py` measures whether `why` **answers**, not just whether records bind: it asks about 40 real locations per repository (half of them decision-linked, half random live symbols) and classifies each reply. The results are published in [extraction-recall.md](docs/extraction-recall.md) instead of asserted: gson 40% line-level, express 27%, cobra 12%, flask 12%.

- A sixth measured project, `BurntSushi/ripgrep` (Rust), exercises the sixth parser on real code: 20883 nodes / 121893 edges / 227 records / **28 decisions**, 22 of them bound. Its 121893 edges are the largest graph measured, and 82% of its decisions reach a code line — the highest of the six, because ripgrep writes commit bodies that name what changed. Only the C++ parser now has no measured project behind it.
- `scripts/summarize_graph.py` prints one graph's languages, decision counts, bound decisions and structural sanity, so a measurement does not have to be retyped into a document by hand.

- A C macro with a body is no longer parsed as a function. TEST(suite, name) { ... } arrives from tree-sitter as a unction_definition named after the macro, so every TEST in a file became a node called TEST; because call edges match on name, those nodes then fanned out to each other. On mtlib/fmt that turned 1500 nodes into 416k edges. An all-caps name is now treated as a macro, which is the C/C++ convention.
- The edge table stores one row per (from, to, kind). A call site used to emit one row per occurrence, so a function calling ormat fifty times wrote fifty identical rows: measured across five repositories, 6-12% of edge rows were duplicates, and on fmt one template helper held 1026 rows pointing at 18 targets. Counts drop 8-26% per project (express 1460 -> 1124, gson 78211 -> 61905, ripgrep 121893 -> 90380).
- A seventh measured project, mtlib/fmt (C++), closes the last unmeasured parser: 24899 nodes / 104335 edges / 248 records / **55 decisions**, 47 of them bound. All seven parsers now have a real repository behind them, so "7 languages" is measured rather than a list of grammars.
- scripts/measure_all_projects.py prints every project's index-time node count, live symbol count, edge count and decision breakdown in one run, so a table is filled from measurement instead of from memory.

## Removed

- Conventional-commit subjects are no longer presented as decisions; they stay queryable as events with `--include-events`.
- The generic `use` / `avoid` opposite pair, which matched inside ordinary English words.
- The bundled sample decisions. `SAMPLE_DECISIONS` was written into the graph whenever a repository recorded no rationale, so a project with no decisions was shown five invented ones (including "PR #48 · Issue #31"). `why` now reports that it has no record instead.
- The Dgraph backend and the `--backend` flag on every command ([ADR-006](docs/adr/006-drop-dgraph-backend.md)): `src/codegraph/graph/` (503 lines), `docker-compose.yml`, `.env.example`, `pydgraph`, the Dgraph tests and the `codegraph.backend` editor setting. One of its paths printed sample data, one ignored the flag, one always crashed, and no shipped query needed a graph database.
- `docs/prompts/`, an internal agent-prompt pack that did not belong in a public repository.
- The dead `method` filter in the web UI. No parser emits a node of kind `method` (methods are `function`), so ticking it filtered the graph to nothing.
