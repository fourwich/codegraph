"""codegraph index: parse sources across Git history and persist the graph."""

from __future__ import annotations

import logging
import re
import sqlite3
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import replace as replace_commit
from datetime import datetime, timedelta, timezone
from hashlib import blake2b
from pathlib import Path

import typer
from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

from codegraph.decisions.sources import extract_all
from codegraph.git.diff import get_changed_lines
from codegraph.git.history import CommitInfo, GitHistory
from codegraph.i18n import help_text, t
from codegraph.models import (
    CodeNode,
    Decision,
    DecisionTier,
    Edge,
    normalize_location_path,
)
from codegraph.parser.base import CallSite
from codegraph.parser.registry import get_parser_for_path, is_supported_source
from codegraph.storage import (
    clear_graph,
    connect,
    count_decisions,
    count_edges,
    count_nodes,
    db_path_for_root,
    get_index_state,
    insert_decision_links,
    insert_decisions,
    insert_edges,
    insert_nodes,
    load_edges,
    load_nodes,
    query_all_decisions,
    set_index_state,
    source_fingerprint,
    update_indexed_files,
)

console = Console()
logger = logging.getLogger(__name__)

# A decision that claims thousands of lines is not a line-level fact.
MAX_BINDING_FILES = 10
MAX_BINDING_LINES = 250

# Governed (ADR-style) binding stays deliberately small.
MAX_GOVERNED_FILES = 12
MAX_GOVERNED_NODES_PER_FILE = 60
MAX_GOVERNED_NODES = 200

GOVERNS_FRONT_MATTER = re.compile(r"^\s*governs\s*:\s*(?P<paths>.+)$", re.IGNORECASE | re.MULTILINE)
GOVERNS_COMMENT = re.compile(
    r"<!--\s*governs?\s*:\s*(?P<paths>.*?)\s*-->", re.IGNORECASE | re.DOTALL
)
BACKTICKED_PATH = re.compile(
    r"`{1,2}([A-Za-z0-9_./-]+\.(?:py|ts|tsx|js|mjs|cjs|java|go|rs|cpp|cc|cxx|hpp|hh|hxx|h))`{1,2}"
)
# reStructuredText marks a literal with double backticks (``redirect``), markdown
# with one. Matching only the single form meant a Python project's changelog —
# Flask writes everything as ``name`` — bound far less than it should.
BACKTICKED_IDENT = re.compile(r"`{1,2}([A-Za-z_][A-Za-z0-9_.]*)`{1,2}")


def is_distinctive_identifier(ident: str) -> bool:
    """True when a backticked word is specific enough to identify code.

    Stops prose words like `index` or `decision` from binding an ADR to random
    symbols.
    """
    if len(ident) < 6:
        return False
    return "_" in ident or ident[0].isupper() or len(ident) >= 10

SKIP_DIRS = {
    "node_modules",
    ".git",
    "dist",
    "build",
    ".venv",
    "venv",
    "__pycache__",
    ".codegraph",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "target",
    ".cargo",
    "vendor",
}

INDEX_FORMAT = 3


def resolve_repo_path(path: Path) -> Path:
    """Resolve and validate the repository path."""
    target = path.expanduser().resolve()
    if not target.exists():
        raise typer.BadParameter(f"Path not found: {path}")
    return target


def is_skipped_path(root: Path, file_path: str) -> bool:
    """Return True when a repo-relative path should be ignored."""
    parts = Path(file_path).parts
    return any(part in SKIP_DIRS for part in parts)


def parse_source_text(path_str: str, text: str) -> tuple[list[CodeNode], list[Edge]]:
    """Parse in-memory source text into nodes and edges."""
    parser = get_parser_for_path(Path(path_str))
    if parser is None:
        return [], []
    # Tree-sitter parsers read from disk; use a side channel via monkeypatch-like temp parse.
    nodes = parser.parse_text(path_str, text) if hasattr(parser, "parse_text") else []
    edges = parser.extract_edges(nodes) if nodes else []
    return nodes, edges


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _identify_nodes(nodes: list[CodeNode]) -> list[CodeNode]:
    """Return declarations in parent order with identities independent of line numbers."""
    by_uid = {node.uid: node for node in nodes}
    ordered: dict[str, CodeNode] = {}
    counts: Counter[tuple[str, str, str, str, str]] = Counter()
    siblings = Counter((n.parent_uid, n.kind, n.name, n.signature) for n in nodes)

    def identify(node: CodeNode) -> None:
        if node.uid in ordered:
            return
        parent = by_uid.get(node.parent_uid or "")
        if parent is not None:
            identify(parent)
        scope = parent.identity if parent is not None else ""
        duplicate = siblings[(node.parent_uid, node.kind, node.name, node.signature)] > 1
        key = (scope, node.kind, node.name, node.signature, node.source_digest if duplicate else "")
        occurrence = counts[key]
        counts[key] = occurrence + 1
        if (
            not scope and node.kind == "function" and node.signature in {"", "()"}
            and not duplicate
        ):
            node.identity = node.name
        else:
            identity = repr((*key, occurrence)).encode("utf-8")
            node.identity = blake2b(identity, digest_size=16).hexdigest()
        ordered[node.uid] = node

    for node in nodes:
        identify(node)
    return list(ordered.values())


def _edge_key(edge: Edge) -> tuple[str, str, str]:
    return edge.from_uid, edge.to_uid, edge.kind


def ingest_commit(
    history: GitHistory,
    commit: CommitInfo,
    live: dict[tuple[str, str], list[CodeNode]],
    all_nodes: list[CodeNode],
    all_edges: list[Edge],
    call_sites: dict[str, list[CallSite]] | None = None,
    active_edges: dict[tuple[str, str, str], Edge] | None = None,
    *,
    file_updates: dict[str, str | None] | None = None,
) -> None:
    """Version declarations and re-resolve live edges in the changed snapshot."""
    calls = call_sites if call_sites is not None else {}
    previous_edges = active_edges if active_edges is not None else {
        _edge_key(edge): edge for edge in all_edges if edge.valid_to is None
    }
    changed = False
    files: dict[str, dict[tuple[str, str], CodeNode]] = {}
    for key, versions in live.items():
        if versions[-1].valid_to is None:
            files.setdefault(key[0], {})[key] = versions[-1]
    for rel in dict.fromkeys(commit.changed_files):
        path = normalize_location_path(rel)
        if is_skipped_path(history.root, path) or not is_supported_source(Path(path)):
            continue
        parser = get_parser_for_path(Path(path))
        if parser is None:
            continue
        before = files.get(path, {})
        if any(_as_utc(node.valid_from) > commit.timestamp for node in before.values()):
            continue
        text = history.get_file_at_commit(commit.sha, rel)
        if file_updates is not None:
            file_updates[path] = source_fingerprint(text) if text else None
        parsed = parser.parse_text(path, text, commit.sha, commit.timestamp) if text else []
        sites = list(parser._calls)
        changed |= calls.get(path, []) != sites
        calls[path] = sites
        canonical: dict[str, str] = {}
        for node in _identify_nodes(parsed):
            key = (path, node.identity)
            existing = before.pop(key, None)
            original_uid = node.uid
            node.parent_uid = canonical.get(node.parent_uid or "", node.parent_uid)
            if existing is not None and (
                existing.uid == node.uid
                or (
                    existing.line_start == node.line_start
                    and existing.line_end == node.line_end
                    and existing.source_digest == node.source_digest
                    and existing.parent_uid == node.parent_uid
                )
            ):
                canonical[original_uid] = existing.uid
                continue
            node.lineage = (existing.lineage or existing.uid) if existing else original_uid
            if existing is not None:
                existing.valid_to = commit.timestamp
            canonical[original_uid] = node.uid
            versions = live.setdefault(key, [])
            versions.append(node)
            all_nodes.append(node)
            changed = True
        for node in before.values():
            node.valid_to = commit.timestamp
            changed = True
    if not changed:
        return
    current = [versions[-1] for versions in live.values() if versions[-1].valid_to is None]
    edge_parser = get_parser_for_path(Path("calls.py"))
    assert edge_parser is not None
    resolved = {
        _edge_key(edge): edge for edge in edge_parser.extract_edges(
            current, calls=[call for sites in calls.values() for call in sites]
        )
    }
    changed_edges = {
        key for key in previous_edges.keys() & resolved.keys()
        if previous_edges[key].resolution != resolved[key].resolution
        or previous_edges[key].line != resolved[key].line
    }
    for edge_key in (previous_edges.keys() - resolved.keys()) | changed_edges:
        previous_edges.pop(edge_key).valid_to = commit.timestamp
    for edge_key in sorted(resolved.keys() - previous_edges.keys()):
        edge = resolved[edge_key]
        edge.valid_from = commit.timestamp
        previous_edges[edge_key] = edge
        all_edges.append(edge)


def load_decisions(
    repo_path: Path,
    depth: int,
    use_llm: bool = False,
    llm_model: str = "llama3.2",
    progress_console: Console | None = None,
    *,
    commits: Iterable[CommitInfo] | None = None,
    history: GitHistory | None = None,
) -> list[Decision]:
    """Extract decisions from the repository's own history and documents.

    Nothing is fabricated: a repository whose commits and documents carry no
    rationale produces no decisions, and the index says so.

    Args:
        progress_console: Where human-readable output goes; defaults to stdout
            but is stderr when `--json` is in use so stdout stays parseable.
    """
    decisions = extract_all(
        repo_path, depth=depth, use_llm=use_llm, llm_model=llm_model,
        commits=commits, history=history
    )
    if not decisions:
        (progress_console or console).print(
            "[yellow]warn[/] No decisions found in commits, ADRs or CHANGELOG. "
            "The graph will hold structure only."
        )
        (progress_console or console).print(
            "[dim]Record why in a commit message ('... because ...'), an ADR, "
            "or a CHANGELOG entry, then re-run index.[/]"
        )
    return decisions


def _ingest_working_tree(
    root: Path,
    all_nodes: list[CodeNode],
    all_edges: list[Edge],
    jobs: int = 0,
    *,
    file_updates: dict[str, str | None] | None = None,
) -> None:
    """Parse files currently on disk when Git history is unavailable."""
    from codegraph.parser.parallel import parse_files_parallel
    from codegraph.parser.registry import is_supported_source

    now = datetime.now(timezone.utc)
    items: list[tuple[str, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or not is_supported_source(path):
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        rel = normalize_location_path(str(path.relative_to(root)))
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning("Read failed %s: %s", path, exc)
            continue
        items.append((rel, text))
        if file_updates is not None:
            file_updates[rel] = source_fingerprint(text)

    nodes, edges = parse_files_parallel(
        items, commit_sha="WORKTREE", valid_from=now, jobs=jobs
    )
    for file_nodes in _by_file(nodes).values():
        for node in _identify_nodes(file_nodes):
            node.lineage = node.uid
    all_nodes.extend(nodes)
    all_edges.extend(edges)




def _commit_sha_from_ref(source_ref: str) -> str:
    """Extract a hex sha from a source_ref like 'commit abc123...'."""
    for token in source_ref.replace(":", " ").split():
        if len(token) >= 7 and all(c in "0123456789abcdefABCDEF" for c in token):
            return token
    return ""


def parse_governs(text: str) -> list[str]:
    """Return the code paths a document declares it governs.

    Two forms are recognised, so both MD/ADR conventions work:

    * a front-matter or inline line `governs: src/a.py, src/b/`
    * an HTML comment `<!-- governs: src/a.py -->`
    """
    out: list[str] = []
    for pattern in (GOVERNS_FRONT_MATTER, GOVERNS_COMMENT):
        for match in pattern.finditer(text or ""):
            for raw in re.split(r"[,\s]+", match.group("paths").strip()):
                value = normalize_location_path(raw).strip("`'\"*-")
                if value and value not in out:
                    out.append(value)
    return out


def _by_file(nodes: list[CodeNode]) -> dict[str, list[CodeNode]]:
    by_file: dict[str, list[CodeNode]] = {}
    for node in nodes:
        by_file.setdefault(node.file_path, []).append(node)
    return by_file


def _governed_nodes(
    text: str,
    by_file: dict[str, list[CodeNode]],
    node_names: dict[str, list[CodeNode]],
) -> list[tuple[str, CodeNode]]:
    """Resolve the code a prose decision points at.

    Sources, in order of precision: an explicit `governs:` declaration, a
    backticked source path, and a backticked identifier that is a real node name.
    """
    targets: list[tuple[str, CodeNode]] = []
    seen: set[tuple[str, str]] = set()

    def add(path: str, node: CodeNode) -> None:
        key = (path, node.uid)
        if key not in seen and len(targets) < MAX_GOVERNED_NODES:
            seen.add(key)
            targets.append((path, node))

    declared = parse_governs(text)
    paths = declared or [normalize_location_path(p) for p in BACKTICKED_PATH.findall(text)]
    for value in paths:
        if len(targets) >= MAX_GOVERNED_NODES:
            break
        if value in by_file:
            for node in by_file[value][:MAX_GOVERNED_NODES_PER_FILE]:
                add(value, node)
            continue
        prefix = value.rstrip("/") + "/"
        matched = sorted(f for f in by_file if f.startswith(prefix))
        for file_path in matched[:MAX_GOVERNED_FILES]:
            if len(targets) >= MAX_GOVERNED_NODES:
                break
            for node in by_file[file_path][:MAX_GOVERNED_NODES_PER_FILE]:
                add(file_path, node)

    if declared or targets:
        return targets

    for ident in BACKTICKED_IDENT.findall(text):
        candidates = node_names.get(ident, [])
        if not candidates and "." in ident:
            # ``app.route`` names a symbol on a module; the last segment is the
            # candidate, and it still has to be unique to bind.
            candidates = node_names.get(ident.rsplit(".", 1)[-1], [])
        if not candidates:
            continue
        files = {n.file_path for n in candidates}
        if len(files) > 3:
            continue  # too generic to be evidence about code
        # A name defined in exactly one file is unambiguous no matter how it is
        # spelled, so short identifiers like `redirect` bind when they are unique.
        unique = len(files) == 1 and len(ident) >= 4
        if not unique and not is_distinctive_identifier(ident):
            continue
        for node in candidates[:MAX_GOVERNED_NODES_PER_FILE]:
            add(node.file_path, node)
    return targets


def _read_decision_text(root: Path, decision: Decision) -> str:
    """Read the document a prose decision came from, when it is a local file."""
    if decision.source.value != "adr" or not decision.file_path.endswith(".md"):
        return ""
    path = (root / decision.file_path).resolve()
    try:
        if path.is_file() and path.is_relative_to(root):
            return path.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return ""
    return ""


def cap_links(
    links: list[tuple[str, str, str, int]],
    *,
    max_files: int = MAX_BINDING_FILES,
    max_lines: int = MAX_BINDING_LINES,
) -> list[tuple[str, str, str, int]]:
    """Drop bindings that claim too much code to be a line-level fact.

    A commit that touched half the repository is provenance for a whole change,
    not evidence about a single line; such decisions stay reachable through the
    commit-level fallback instead of claiming hundreds of line links.
    """
    grouped: dict[str, list[tuple[str, str, str, int]]] = {}
    for item in links:
        grouped.setdefault(item[0], []).append(item)
    kept: list[tuple[str, str, str, int]] = []
    dropped = 0
    for decision_uid, items in grouped.items():
        files = {item[2] for item in items}
        if len(files) > max_files or len(items) > max_lines:
            dropped += 1
            logger.debug(
                "No line binding for %s: %s file(s), %s line(s)",
                decision_uid,
                len(files),
                len(items),
            )
            continue
        kept.extend(items)
    if dropped:
        logger.info("Kept commit-level binding for %s over-broad decision(s)", dropped)
    return kept


def bind_decisions_to_lines(
    root: Path,
    decisions: list[Decision],
    nodes: list[CodeNode],
    commit_times: dict[str, datetime] | None = None,
) -> list[tuple[str, str, str, int]]:
    """Bind decisions to the code they describe.

    Commit decisions bind to the changed lines that fall inside a CodeNode.
    Decisions without a commit (ADRs, CHANGELOG entries) bind to the code they
    name: an explicit `governs:` declaration, a backticked source path, or a
    backticked identifier that matches a node name.

    Returns:
        Rows for decision_code_links: (decision_uid, node_uid, file_path, line).
    """
    links: list[tuple[str, str, str, int]] = []
    by_file = _by_file(nodes)
    governed_by_file = {
        path: sorted(
            (node for node in items if node.valid_to is None), key=lambda node: node.line_start
        )
        for path, items in by_file.items()
    }
    governed_names: dict[str, list[CodeNode]] = {}
    for items in governed_by_file.values():
        for node in items:
            governed_names.setdefault(node.name, []).append(node)

    for decision in decisions:
        sha = _commit_sha_from_ref(decision.source_ref)
        if not sha:
            # Fall back to the decision's own file:line if present
            if decision.file_path and decision.line:
                matches = [
                    n
                    for n in by_file.get(decision.file_path, [])
                    if n.contains_line(decision.line)
                ]
                if matches:
                    node = min(matches, key=lambda n: n.line_end - n.line_start)
                    links.append((decision.uid, node.uid, decision.file_path, decision.line))
                continue
            if decision.tier is DecisionTier.DECISION:
                text = _read_decision_text(root, decision)
                haystack = "\n".join(
                    [decision.content, decision.reason, *decision.alternatives, text]
                )
                for path, node in _governed_nodes(haystack, governed_by_file, governed_names):
                    links.append((decision.uid, node.uid, path, node.line_start))
            continue

        if commit_times is not None and sha not in commit_times:
            # A branch commit may use different coordinates from the merge snapshot.
            # Keep its decision for file context without claiming a line match.
            continue
        at = commit_times[sha] if commit_times is not None else _as_utc(decision.timestamp)
        changed = get_changed_lines(root, sha)
        if not changed and decision.file_path and decision.line:
            changed = {decision.file_path: [decision.line]}
        if len(changed) > MAX_BINDING_FILES:
            continue
        decision_links: list[tuple[str, str, str, int]] = []
        for file_path, lines in changed.items():
            candidates = sorted(
                (n for n in by_file.get(file_path, [])
                 if _as_utc(n.valid_from) <= at
                 and (n.valid_to is None or at < _as_utc(n.valid_to))),
                key=lambda n: (n.line_end - n.line_start, n.uid),
            )
            for line in lines:
                hit = next((n for n in candidates if n.contains_line(line)), None)
                if hit is not None:
                    decision_links.append((decision.uid, hit.uid, file_path, line))
                    if len(decision_links) > MAX_BINDING_LINES:
                        break
            if len(decision_links) > MAX_BINDING_LINES:
                break
        links.extend(cap_links(decision_links))
    return links


class GraphShrinkError(RuntimeError):
    """Raised when an incremental run would shrink the stored graph."""


def guard_node_collapse(new_count: int, previous_count: int, *, replace: bool) -> None:
    """Refuse an incremental write that would drop most of the stored graph.

    A full rebuild or a first index may legitimately produce any count; an
    incremental merge must never shrink the graph by more than half.

    Args:
        new_count: Node versions about to be written.
        previous_count: Node versions currently stored.
        replace: True when the write is a full rebuild.

    Raises:
        GraphShrinkError: When the write would lose data.
    """
    if replace or previous_count <= 0:
        return
    if new_count < previous_count * 0.5:
        raise GraphShrinkError(
            f"node count would drop from {previous_count} to {new_count}; "
            "this looks like a lost-history rebuild"
        )


def write_sqlite_graph(
    db_path: Path,
    nodes: list[CodeNode],
    edges: list[Edge],
    decisions: list[Decision],
    links: list[tuple[str, str, str, int]] | None = None,
    *,
    replace: bool = True,
    expected_state: dict | None = None,
    state: dict | None = None,
    calls: dict[str, list[CallSite]] | None = None,
    old_calls: dict[str, list[CallSite]] | None = None,
    file_updates: dict[str, str | None] | None = None,
) -> tuple[int, int, int]:
    """Publish a complete graph in one transaction, writing only changed rows."""
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if expected_state is not None and get_index_state(conn) != expected_state:
                raise GraphShrinkError("the index changed during this run; retry indexing")
            if replace:
                clear_graph(conn, commit=False)
            stored_nodes = {} if replace else {n.uid: n for n in load_nodes(conn)}
            stored_decisions = {} if replace else {d.uid: d for d in query_all_decisions(conn)}
            active_uids = {n.uid for n in nodes}
            stored_edges = {} if replace else {
                (*_edge_key(edge), edge.valid_from): edge for edge in load_edges(conn)
            }
            insert_nodes(conn, [
                node for node in nodes
                if node.model_dump(exclude={"signature"}) != (
                    stored_nodes[node.uid].model_dump(exclude={"signature"})
                    if node.uid in stored_nodes else {}
                )
            ], commit=False)
            new_edges = []
            for edge in edges:
                if edge.from_uid not in active_uids or edge.to_uid not in active_uids:
                    continue
                key = (*_edge_key(edge), edge.valid_from)
                old = stored_edges.get(key)
                if old is None:
                    new_edges.append(edge)
                elif old.valid_to != edge.valid_to:
                    conn.execute(
                        "UPDATE edges SET valid_to = ? "
                        "WHERE from_uid = ? AND to_uid = ? AND kind = ? AND valid_from IS ?",
                        (edge.valid_to.isoformat() if edge.valid_to else None,
                         *key[:3], edge.valid_from.isoformat() if edge.valid_from else None),
                    )
            insert_edges(conn, new_edges, commit=False)
            decision_uids = {d.uid for d in decisions}
            conn.executemany(
                "DELETE FROM decisions WHERE uid = ?",
                ((uid,) for uid in stored_decisions.keys() - decision_uids),
            )
            insert_decisions(conn, [
                d for d in decisions if d != stored_decisions.get(d.uid)
            ], commit=False)
            previous = {
                (uid, path, line): node for uid, node, path, line in conn.execute(
                    "SELECT decision_uid, node_uid, file_path, line FROM decision_code_links"
                )
            }
            desired = {
                (uid, path, line): node for uid, node, path, line in reversed(links or [])
            }
            removed = [
                key for key, node in previous.items() if desired.get(key) != node
            ]
            conn.executemany(
                "DELETE FROM decision_code_links WHERE decision_uid = ? AND file_path = ? "
                "AND line = ?", removed,
            )
            insert_decision_links(conn, [
                (uid, node, path, line) for (uid, path, line), node in desired.items()
                if previous.get((uid, path, line)) != node
            ], commit=False)
            if calls is not None:
                old_calls = old_calls or {}
                for path in calls.keys() | old_calls.keys():
                    if calls.get(path) == old_calls.get(path):
                        continue
                    conn.execute("DELETE FROM call_sites WHERE file_path = ?", (path,))
                    conn.executemany(
                        "INSERT INTO call_sites VALUES (?, ?, ?, ?)", calls.get(path, [])
                    )
            if file_updates:
                update_indexed_files(conn, file_updates)
            stats = count_nodes(conn), count_edges(conn), count_decisions(conn)
            if state is not None:
                set_index_state(conn, {
                    **state, "nodes": stats[0], "edges": stats[1], "decisions": stats[2],
                    "generation": uuid.uuid4().hex,
                })
        return stats
    finally:
        conn.close()


def _build_index(
    root: Path,
    db_path: Path,
    depth: int,
    jobs: int,
    full: bool,
    use_llm: bool,
    llm_model: str,
    progress: Progress,
) -> tuple[int, tuple[int, int, int]]:
    task = progress.add_task("Read Git history", total=None)
    try:
        history = GitHistory(root)
        head = history.head_sha()
    except ValueError:
        history, head = None, ""

    options = {"format": INDEX_FORMAT, "depth": depth, "llm": llm_model if use_llm else ""}
    state: dict = {}
    nodes: list[CodeNode] = []
    edges: list[Edge] = []
    old_calls: dict[str, list[CallSite]] = {}
    old_decisions: list[Decision] = []
    old_links: list[tuple[str, str, str, int]] = []
    incremental = False
    if db_path.is_file():
        conn = connect(db_path)
        try:
            conn.execute("BEGIN")
            state = get_index_state(conn)
            current_counts = count_nodes(conn), count_edges(conn), count_decisions(conn)
            incremental = (
                not full and bool(head and state.get("head")) and history is not None
                and all(state.get(key) == value for key, value in options.items())
                and current_counts == tuple(
                    state.get(k) for k in ("nodes", "edges", "decisions")
                )
                and (head == state["head"] or history.first_parent_contains(head, state["head"]))
            )
            if incremental:
                nodes = load_nodes(conn)
                edges = load_edges(conn)
                for caller, callee, line, path in conn.execute("SELECT * FROM call_sites"):
                    old_calls.setdefault(path, []).append((caller, callee, line, path))
                old_decisions = [
                    d for d in query_all_decisions(conn) if _commit_sha_from_ref(d.source_ref)
                ]
                old_links = conn.execute(
                    "SELECT l.decision_uid, l.node_uid, l.file_path, l.line "
                    "FROM decision_code_links l JOIN decisions d ON l.decision_uid = d.uid "
                    "WHERE d.source_ref LIKE 'commit %'"
                ).fetchall()
        finally:
            conn.close()

    pending = []
    if history is not None and head:
        pending = list(reversed(history.first_parent_commits(
            head, depth=None if incremental else depth,
            after=state["head"] if incremental else None,
        )))
    progress.update(task, completed=1, total=1)
    task = progress.add_task("Parse snapshots", total=len(pending) or 1)
    previous_count = len(nodes)
    effective_time = datetime.fromisoformat(state["time"]) if incremental else None
    commit_times = {}
    calls = old_calls.copy()
    file_updates: dict[str, str | None] = {}
    if history is not None and head:
        live = {(n.file_path, n.identity): [n] for n in nodes if n.valid_to is None}
        live_edges = {_edge_key(e): e for e in edges if e.valid_to is None}
        for index, commit in enumerate(pending):
            effective_time = (
                max(commit.timestamp, effective_time + timedelta(microseconds=1))
                if effective_time is not None else commit.timestamp
            )
            commit_times[commit.sha] = effective_time
            paths = commit.changed_files
            if index == 0 and not incremental:
                paths = history.list_files_at_commit(commit.sha)
            snapshot = replace_commit(commit, timestamp=effective_time, changed_files=paths)
            ingest_commit(
                history, snapshot, live, nodes, edges, calls, live_edges,
                file_updates=file_updates,
            )
            progress.advance(task)
    else:
        _ingest_working_tree(root, nodes, edges, jobs=jobs, file_updates=file_updates)
    progress.update(task, completed=len(pending) or 1)

    task = progress.add_task("Extract and bind decisions", total=None)
    fresh = load_decisions(
        root, depth, use_llm=use_llm, llm_model=llm_model,
        progress_console=progress.console,
        commits=history.decision_commits(pending) if history is not None else (),
        history=history,
    )
    decisions = old_decisions + fresh
    links = old_links + bind_decisions_to_lines(root, fresh, nodes, commit_times)
    progress.update(task, completed=1, total=1)
    guard_node_collapse(len(nodes), previous_count, replace=not incremental)
    task = progress.add_task("Save graph", total=None)
    stats = write_sqlite_graph(
        db_path, nodes, edges, decisions, links, replace=not incremental, expected_state=state,
        state={
            **options, "head": head, "time": effective_time.isoformat() if effective_time else "",
        },
        calls=calls, old_calls=old_calls, file_updates=file_updates,
    )
    progress.update(task, completed=1, total=1)
    return len(pending), stats


def index_command(
    path: Path = typer.Argument(
        ...,
        help=help_text("Repository or directory path to index", "要索引的仓库或目录路径"),
        metavar="PATH",
    ),
    depth: int = typer.Option(
        100,
        "--depth",
        help=help_text("How many recent commits to walk (default 100)", "回溯提交数（默认 100）"),
        metavar="N",
        min=1,
    ),
    use_llm: bool = typer.Option(
        False,
        "--use-llm",
        help=help_text(
            "Use local Ollama to extract decisions when rules miss",
            "规则没抽到时用本地 Ollama 补抽决策",
        ),
    ),
    llm_model: str = typer.Option(
        "llama3.2",
        "--llm-model",
        help="Ollama model name for --use-llm",
        metavar="MODEL",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit machine-readable JSON summary",
    ),
    jobs: int = typer.Option(
        0,
        "--jobs",
        help="Parallel parse workers (0 = CPU-1)",
        metavar="N",
    ),
    full: bool = typer.Option(
        False,
        "--full",
        help="Force full rebuild (ignore incremental state)",
    ),
) -> None:
    """Parse Git history with tree-sitter and persist the code graph.

    Args:
        path: Repository root or subdirectory.
        depth: Max commits to walk.
    """
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    try:
        target = resolve_repo_path(path)
    except typer.BadParameter as exc:
        console.print(f"[bold red]Invalid argument[/] {exc}")
        raise typer.Exit(code=2) from exc

    root = target if target.is_dir() else target.parent
    try:
        root = GitHistory(root).root.resolve()
    except ValueError:
        pass
    stream_console = Console(stderr=True) if as_json else console
    stream_console.print(f"[bold cyan]Indexing[/] {root} ... [dim]depth={depth}[/]")
    db_path = db_path_for_root(root)
    try:
        with Progress(
            SpinnerColumn(), TextColumn("{task.description}"), BarColumn(),
            TextColumn("{task.completed}/{task.total}"), TimeElapsedColumn(),
            console=stream_console,
        ) as progress:
            commit_count, (node_count, edge_count, decision_count) = _build_index(
                root, db_path, depth, jobs, full, use_llm, llm_model, progress
            )
    except (GraphShrinkError, sqlite3.Error) as exc:
        stream_console.print(f"[bold red]Refusing to write[/] {exc}")
        stream_console.print("[dim]Existing graph left untouched.[/]")
        raise typer.Exit(code=4) from exc

    if as_json:
        import json as jsonlib

        typer.echo(
            jsonlib.dumps(
                {
                    "root": str(root),
                    "commits": commit_count,
                    "nodes": node_count,
                    "edges": edge_count,
                    "decisions": decision_count,
                },
                ensure_ascii=False,
            )
        )
        return

    console.print()
    if node_count == 0:
        # Nothing parsed means the next command has nothing to read. Say so, so the empty
        # result is not discovered one step later with no explanation. The exit code
        # stays 0: the index genuinely ran, and a caller may be seeding sources later.
        console.print(
            f"[bold yellow]{t('index.nothing_parsed')}[/]  [bold]{root}[/]"
        )
        console.print(f"  [dim]{t('index.nothing_parsed_hint')}[/]")
        console.print(
            f"  [dim]{t('index.nothing_parsed_files')}: "
            ".py .ts .tsx .js .java .go .rs .cpp[/]"
        )
    else:
        console.print(f"[bold green]{t('index.complete')}[/]  [bold]{root}[/]")
    console.print(f"  · Commits walked: [bold]{commit_count}[/]")
    console.print(f"  · Nodes: [bold]{node_count}[/]")
    console.print(f"  · Edges: [bold]{edge_count}[/]")
    console.print(f"  · Decisions: [bold]{decision_count}[/]")
    console.print(f"  · Database: [bold]{db_path_for_root(root)}[/]")
    if node_count > 0:
        # Only point at a next step that will actually return something.
        console.print(
            f"[dim]{t('index.next_step')}: codegraph why <file>:<line>[/]"
        )


app = typer.Typer(help="Index a codebase from Git history (tree-sitter + SQLite)")

if __name__ == "__main__":
    app()
