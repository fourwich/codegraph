"""SQLite graph store: nodes, edges, and decisions persistence."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from hashlib import blake2b
from pathlib import Path

from codegraph.models import CodeNode, Decision, DecisionTier, Edge, normalize_location_path

DEFAULT_DB_REL = Path(".codegraph") / "graph.db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS nodes (
  uid TEXT PRIMARY KEY,
  kind TEXT,
  name TEXT,
  file_path TEXT,
  line_start INT,
  line_end INT,
  language TEXT,
  parent_uid TEXT,
  valid_from TEXT,
  valid_to TEXT,
  commit_sha TEXT,
  identity TEXT DEFAULT '',
  lineage TEXT DEFAULT '',
  source_digest TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS decision_code_links (
  decision_uid TEXT NOT NULL,
  node_uid TEXT NOT NULL,
  file_path TEXT NOT NULL,
  line INTEGER NOT NULL,
  commit_sha TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (decision_uid, file_path, line)
);
CREATE INDEX IF NOT EXISTS idx_dcl_file_line ON decision_code_links(file_path, line);
CREATE INDEX IF NOT EXISTS idx_dcl_decision ON decision_code_links(decision_uid);
CREATE TABLE IF NOT EXISTS edges (
  from_uid TEXT,
  to_uid TEXT,
  kind TEXT,
  file_path TEXT,
  line INT,
  valid_from TEXT,
  valid_to TEXT,
  resolution TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS call_sites (
  caller TEXT NOT NULL,
  callee TEXT NOT NULL,
  line INTEGER NOT NULL,
  file_path TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_calls_file ON call_sites(file_path);
CREATE TABLE IF NOT EXISTS indexed_files (
  file_path TEXT PRIMARY KEY,
  digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS index_state (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
  uid TEXT PRIMARY KEY,
  content TEXT,
  reason TEXT,
  alternatives TEXT,
  status TEXT,
  source TEXT,
  source_ref TEXT,
  timestamp TEXT,
  author TEXT,
  file_path TEXT,
  line INT,
  constraints TEXT,
  confidence REAL,
  category TEXT,
  tier TEXT DEFAULT 'decision'
);
"""

# Columns added when upgrading older local DBs
_NODE_MIGRATIONS = (
    ("valid_from", "TEXT"),
    ("valid_to", "TEXT"),
    ("commit_sha", "TEXT"),
    ("identity", "TEXT DEFAULT ''"),
    ("lineage", "TEXT DEFAULT ''"),
    ("source_digest", "TEXT DEFAULT ''"),
)


def db_path_for_root(root: Path) -> Path:
    """Return graph.db path under the repository root."""
    return root / DEFAULT_DB_REL


def find_db(start: Path | None = None) -> Path | None:
    """Walk up from `start` looking for an existing graph database.

    `codegraph index <path>` writes the database inside `<path>`, but every query
    command used to look only at the current directory. A first-time user who ran
    `codegraph index some/repo` from their home directory then got "no record" for
    everything, because the query was reading the wrong place. Git solves the same
    problem by walking up to the repository root; this does the same.

    Returns the database path, or None when no ancestor has one.
    """
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        db = candidate / DEFAULT_DB_REL
        if db.is_file():
            return db
        if (candidate / ".git").exists():
            break
    return None


def connect(db_path: Path) -> sqlite3.Connection:
    """Open (and create if needed) the SQLite database."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL;")
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """Create tables and apply lightweight migrations."""
    conn.executescript(SCHEMA_SQL)
    _migrate_nodes(conn)
    _migrate_decision_category(conn)
    _migrate_links(conn)
    edge_columns = {row[1] for row in conn.execute("PRAGMA table_info(edges)")}
    for column in ("valid_from", "valid_to", "resolution"):
        if column not in edge_columns:
            conn.execute(f"ALTER TABLE edges ADD COLUMN {column} TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_nodes_file ON nodes(file_path, line_start)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_nodes_name ON nodes(name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_nodes_lineage ON nodes(lineage)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_live ON edges(valid_to)")
    conn.commit()


def _migrate_decision_category(conn: sqlite3.Connection) -> None:
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(decisions)")}
        if not cols:
            return
        if "category" not in cols:
            conn.execute("ALTER TABLE decisions ADD COLUMN category TEXT DEFAULT 'design'")
        if "tier" not in cols:
            conn.execute("ALTER TABLE decisions ADD COLUMN tier TEXT DEFAULT 'decision'")
    except sqlite3.Error:
        pass


def _migrate_links(conn: sqlite3.Connection) -> None:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(decision_code_links)")}
    if cols and "commit_sha" not in cols:
        conn.execute(
            "ALTER TABLE decision_code_links ADD COLUMN commit_sha TEXT NOT NULL DEFAULT ''"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_dcl_file_line ON decision_code_links(file_path, line)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dcl_decision ON decision_code_links(decision_uid)")


def _migrate_nodes(conn: sqlite3.Connection) -> None:
    """Add missing columns on older nodes tables."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(nodes)")}
    for name, coltype in _NODE_MIGRATIONS:
        if name not in cols:
            conn.execute(f"ALTER TABLE nodes ADD COLUMN {name} {coltype}")


def clear_graph(conn: sqlite3.Connection, *, commit: bool = True) -> None:
    """Delete existing graph rows before a full rebuild.

    Only call this for a full rebuild (`codegraph index --full`, or a first
    index). Incremental runs must use `replace_graph_rows` so previously
    indexed history is preserved.
    """
    conn.execute("DELETE FROM edges")
    conn.execute("DELETE FROM nodes")
    conn.execute("DELETE FROM call_sites")
    conn.execute("DELETE FROM indexed_files")
    conn.execute("DELETE FROM decisions")
    conn.execute("DELETE FROM decision_code_links")
    if commit:
        conn.commit()


def load_nodes(conn: sqlite3.Connection) -> list[CodeNode]:
    """Return every stored CodeNode version, oldest first."""
    rows = conn.execute(
        "SELECT uid, kind, name, file_path, line_start, line_end, language, parent_uid, "
        "valid_from, valid_to, commit_sha, identity, lineage, source_digest "
        "FROM nodes ORDER BY valid_from"
    ).fetchall()
    return [_row_to_node(row) for row in rows]


def load_edges(conn: sqlite3.Connection) -> list[Edge]:
    """Return every stored Edge."""
    rows = conn.execute(
        "SELECT from_uid, to_uid, kind, file_path, line, valid_from, valid_to, resolution "
        "FROM edges"
    ).fetchall()
    return [
        Edge(
            from_uid=str(r[0] or ""),
            to_uid=str(r[1] or ""),
            kind=str(r[2] or "uses"),
            file_path=str(r[3] or ""),
            line=max(int(r[4] or 1), 1),
            valid_from=datetime.fromisoformat(r[5]) if r[5] else None,
            valid_to=datetime.fromisoformat(r[6]) if r[6] else None,
            resolution=r[7] or ("heuristic" if r[2] == "uses" else ""),
        )
        for r in rows
    ]


def _dt(value: datetime | None) -> str | None:
    """Serialize datetime for SQLite storage."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def insert_nodes(
    conn: sqlite3.Connection, nodes: list[CodeNode], *, commit: bool = True
) -> None:
    """Bulk insert node versions."""
    conn.executemany(
        "INSERT OR REPLACE INTO nodes "
        "(uid, kind, name, file_path, line_start, line_end, language, parent_uid, "
        "valid_from, valid_to, commit_sha, identity, lineage, source_digest) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                n.uid,
                n.kind,
                n.name,
                n.file_path,
                n.line_start,
                n.line_end,
                n.language,
                n.parent_uid,
                _dt(n.valid_from),
                _dt(n.valid_to),
                n.commit_sha,
                n.identity,
                n.lineage,
                n.source_digest,
            )
            for n in nodes
        ],
    )
    if commit:
        conn.commit()


def insert_edges(
    conn: sqlite3.Connection, edges: list[Edge], *, commit: bool = True
) -> None:
    """Bulk insert edges, one row per (from, to, kind).

    A call site produces one edge, so a function that calls `format` fifty times
    generated fifty identical `(from, to, kind)` rows. Measured across five
    repositories, 6-12% of all edge rows were such duplicates; on fmt one template
    helper held 1026 rows pointing at 18 targets. The graph is a set of
    relationships, so repeated rows carry no information and inflate every count
    that reports edge totals.

    `file_path` and `line` are kept from the first occurrence: they record where
    the edge was observed, which stays true whichever call site is kept.
    """
    if not edges:
        return
    seen = set()
    rows = []
    for edge in edges:
        key = (edge.from_uid, edge.to_uid, edge.kind, _dt(edge.valid_from))
        if key in seen:
            continue
        seen.add(key)
        resolution = edge.resolution or ("heuristic" if edge.kind == "uses" else "")
        rows.append((*key[:3], edge.file_path, edge.line, key[3], _dt(edge.valid_to), resolution))
    conn.executemany(
        "INSERT INTO edges (from_uid, to_uid, kind, file_path, line, valid_from, valid_to, "
        "resolution) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    if commit:
        conn.commit()


def _tier_value(decision: Decision) -> str:
    """Serialize a decision tier, tolerating plain strings from old callers."""
    tier = getattr(decision, "tier", DecisionTier.DECISION)
    return tier.value if isinstance(tier, DecisionTier) else str(tier)


def insert_decisions(
    conn: sqlite3.Connection, decisions: list[Decision], *, commit: bool = True
) -> None:
    """Bulk insert extracted decisions."""
    conn.executemany(
        "INSERT OR REPLACE INTO decisions "
        "(uid, content, reason, alternatives, status, source, source_ref, timestamp, "
        "author, file_path, line, constraints, confidence, category, tier) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                d.uid,
                d.content,
                d.reason,
                json.dumps(d.alternatives, ensure_ascii=False),
                d.status.value,
                d.source.value,
                d.source_ref,
                _dt(d.timestamp),
                d.author,
                d.file_path,
                d.line,
                json.dumps(d.constraints, ensure_ascii=False),
                d.confidence,
                getattr(d, "category", "design"),
                _tier_value(d),
            )
            for d in decisions
        ],
    )
    if commit:
        conn.commit()


def count_nodes(conn: sqlite3.Connection) -> int:
    """Count stored node versions."""
    row = conn.execute("SELECT COUNT(*) FROM nodes").fetchone()
    return int(row[0]) if row else 0


def count_edges(conn: sqlite3.Connection) -> int:
    """Count stored edges."""
    row = conn.execute("SELECT COUNT(*) FROM edges").fetchone()
    return int(row[0]) if row else 0


def count_decisions(conn: sqlite3.Connection) -> int:
    """Count stored decisions."""
    row = conn.execute("SELECT COUNT(*) FROM decisions").fetchone()
    return int(row[0]) if row else 0


def _row_to_node(row: tuple) -> CodeNode:
    """Map a nodes row to CodeNode."""
    (
        uid,
        kind,
        name,
        path,
        line_start,
        line_end,
        language,
        parent_uid,
        valid_from,
        valid_to,
        commit_sha,
        identity,
        lineage,
        source_digest,
    ) = row
    return CodeNode(
        uid=uid,
        kind=kind,
        name=name,
        file_path=path,
        line_start=line_start,
        line_end=line_end,
        language=language,
        parent_uid=parent_uid,
        valid_from=datetime.fromisoformat(valid_from) if valid_from else datetime.fromtimestamp(0),
        valid_to=datetime.fromisoformat(valid_to) if valid_to else None,
        commit_sha=commit_sha or "",
        identity=identity or "",
        lineage=lineage or "",
        source_digest=source_digest or "",
    )


def find_node_at_line(
    conn: sqlite3.Connection,
    file_path: str,
    line: int,
    at: datetime | None = None,
) -> CodeNode | None:
    """Return the innermost live CodeNode covering file:line.

    A node version is live when ``valid_to`` is NULL or still in the future at
    ``at``. Dead versions (a symbol that moved or was deleted) are never
    returned, so ``why`` cannot answer about a line using a tombstoned node.

    Args:
        conn: Open SQLite connection.
        file_path: Repo-relative source path.
        line: 1-based line number.
        at: Reference instant; defaults to now (UTC).

    Returns:
        The innermost live CodeNode version, or None when the line has no live node.
    """
    reference = at or datetime.now(timezone.utc)
    rows = conn.execute(
        "SELECT uid, kind, name, file_path, line_start, line_end, language, parent_uid, "
        "valid_from, valid_to, commit_sha, identity, lineage, source_digest "
        "FROM nodes WHERE file_path = ? AND line_start <= ? AND line_end >= ? "
        "AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?) "
        "ORDER BY (valid_to IS NULL) DESC, (line_end - line_start) ASC, valid_from DESC "
        "LIMIT 1",
        (file_path, line, line, _dt(reference), _dt(reference)),
    ).fetchall()
    if not rows:
        return None
    return _row_to_node(rows[0])


def find_nodes_by_name(
    conn: sqlite3.Connection,
    name: str,
    *,
    limit: int = 10,
) -> list[CodeNode]:
    """Return the innermost live CodeNode versions whose name equals ``name``.

    `why` requires `path:line`, but a caller usually knows the symbol, not the line.
    This resolves a name to its candidates so the caller can pick one. Several match
    when the same name exists in more than one file, or as a method on more than one
    class; the innermost is first, matching what `find_node_at_line` would return.

    Matching is exact and case-sensitive: a partial or fuzzy match would return the
    wrong symbol, and the caller cannot tell the difference from the card alone.

    Args:
        conn: Open SQLite connection.
        name: Exact symbol name.
        limit: Maximum candidates to return.

    Returns:
        Live versions of that name, most specific first. Empty when nothing matches.
    """
    now = _dt(datetime.now(timezone.utc))
    rows = conn.execute(
        "SELECT uid, kind, name, file_path, line_start, line_end, language, parent_uid, "
        "valid_from, valid_to, commit_sha, identity, lineage, source_digest "
        "FROM nodes WHERE name = ? AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?) "
        "ORDER BY file_path, line_start, uid "
        "LIMIT ?",
        (name, now, now, limit),
    ).fetchall()
    return [_row_to_node(row) for row in rows]


def query_nodes_at(conn: sqlite3.Connection, at: datetime, scope: str) -> list[CodeNode]:
    """Return nodes valid at a timestamp, filtered by file_path prefix."""
    prefix = normalize_location_path(scope).rstrip("/")
    sql = (
        "SELECT uid, kind, name, file_path, line_start, line_end, language, parent_uid, "
        "valid_from, valid_to, commit_sha, identity, lineage, source_digest FROM nodes "
        "WHERE valid_from <= ? AND (valid_to IS NULL OR valid_to > ?) "
    )
    params: list[object] = [_dt(at), _dt(at)]
    if prefix and prefix != ".":
        sql += "AND (file_path = ? OR substr(file_path, 1, length(?)) = ?) "
        params.extend([prefix, prefix + "/", prefix + "/"])
    sql += "ORDER BY file_path, line_start"
    return [_row_to_node(row) for row in conn.execute(sql, params).fetchall()]


def count_edges_at(conn: sqlite3.Connection, at: datetime, scope: str = "") -> int:
    """Count edges whose both endpoints are valid at the given timestamp.

    Scope filters edges by the source node's file_path prefix.
    """
    prefix = normalize_location_path(scope).rstrip("/")
    sql = """
    SELECT COUNT(*) FROM edges e
    WHERE EXISTS (
      SELECT 1 FROM nodes n_from
      WHERE n_from.uid = e.from_uid
        AND n_from.valid_from <= ?
        AND (n_from.valid_to IS NULL OR n_from.valid_to > ?)
    ) AND EXISTS (
      SELECT 1 FROM nodes n_to
      WHERE n_to.uid = e.to_uid
        AND n_to.valid_from <= ?
        AND (n_to.valid_to IS NULL OR n_to.valid_to > ?)
    ) AND (e.valid_from IS NULL OR e.valid_from <= ?)
      AND (e.valid_to IS NULL OR e.valid_to > ?)
    """
    params: list[object] = [_dt(at)] * 6
    if prefix and prefix != ".":
        sql += " AND (e.file_path = ? OR substr(e.file_path, 1, length(?)) = ?)"
        params.extend([prefix, prefix + "/", prefix + "/"])
    row = conn.execute(sql, params).fetchone()
    return int(row[0]) if row else 0


def list_edges_at(
    conn: sqlite3.Connection, at: datetime, scope: str = "", limit: int = 400
) -> list[dict]:
    """Return live edges (both endpoints valid at at) for visualization.

    Each item: {"from_uid", "to_uid", "kind", "file_path", "line"}.
    """
    prefix = normalize_location_path(scope).rstrip("/")
    sql = """
    SELECT e.from_uid, e.to_uid, e.kind, e.file_path, e.line, e.resolution
    FROM edges e
    WHERE EXISTS (
      SELECT 1 FROM nodes n_from
      WHERE n_from.uid = e.from_uid
        AND n_from.valid_from <= ?
        AND (n_from.valid_to IS NULL OR n_from.valid_to > ?)
    ) AND EXISTS (
      SELECT 1 FROM nodes n_to
      WHERE n_to.uid = e.to_uid
        AND n_to.valid_from <= ?
        AND (n_to.valid_to IS NULL OR n_to.valid_to > ?)
    ) AND (e.valid_from IS NULL OR e.valid_from <= ?)
      AND (e.valid_to IS NULL OR e.valid_to > ?)
    """
    params: list[object] = [_dt(at)] * 6
    if prefix and prefix != ".":
        sql += " AND (e.file_path = ? OR substr(e.file_path, 1, length(?)) = ?)"
        params.extend([prefix, prefix + "/", prefix + "/"])
    sql += " ORDER BY e.file_path, e.line, e.from_uid, e.to_uid, e.kind LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return [
        {
            "from_uid": r[0],
            "to_uid": r[1],
            "kind": r[2] or "uses",
            "file_path": r[3] or "",
            "line": r[4] or 0,
            "resolution": r[5] or ("heuristic" if r[2] == "uses" else ""),
        }
        for r in rows
    ]


def scope_matches(path: str, scope: str) -> bool:
    """A scope is an exact file or an ancestor directory."""
    prefix = normalize_location_path(scope).rstrip("/")
    return prefix in {"", "."} or path == prefix or path.startswith(prefix + "/")


def scoped_decisions(
    conn: sqlite3.Connection, scope: str = "", at: datetime | None = None
) -> list[Decision]:
    """Find decisions recorded in scope or linked to code in scope."""
    linked = {
        uid for uid, path in conn.execute(
            "SELECT DISTINCT decision_uid, file_path FROM decision_code_links"
        ) if scope_matches(path, scope)
    } if scope else set()
    cutoff = _dt(at)
    return [
        d for d in query_all_decisions(conn)
        if (cutoff is None or (_dt(d.timestamp) or "") <= cutoff)
        and (scope_matches(d.file_path, scope) or d.uid in linked)
    ]


def symbol_decisions(
    conn: sqlite3.Connection, node: CodeNode, at: datetime
) -> list[Decision]:
    """Resolve links to this symbol lineage, never by reusing a historic line."""
    rows = conn.execute(
        "SELECT DISTINCT d.uid, d.content, d.reason, d.alternatives, d.status, d.source, "
        "d.source_ref, d.timestamp, d.author, d.file_path, d.line, d.constraints, "
        "d.confidence, d.category, d.tier FROM decisions d "
        "JOIN decision_code_links l ON d.uid = l.decision_uid "
        "LEFT JOIN nodes n ON l.node_uid = n.uid "
        "WHERE (l.node_uid = ? OR (? <> '' AND n.lineage = ?)) "
        "AND d.timestamp <= ? ORDER BY d.timestamp DESC, d.uid",
        (node.uid, node.lineage, node.lineage, _dt(at)),
    ).fetchall()
    decisions = [_row_to_decision(row) for row in rows]
    if node.commit_sha and not node.lineage:
        # Legacy Git graphs used historical line coordinates to create their links.
        decisions = [d for d in decisions if d.source.value == "adr"]
    return decisions


def source_fingerprint(text: str) -> str:
    """Fingerprint source coordinates while ignoring checkout newline conversions."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return blake2b(normalized.encode("utf-8"), digest_size=16).hexdigest()


def indexed_file_digest(conn: sqlite3.Connection, path: str) -> str | None:
    row = conn.execute("SELECT digest FROM indexed_files WHERE file_path = ?", (path,)).fetchone()
    return row[0] if row else None


def update_indexed_files(conn: sqlite3.Connection, updates: dict[str, str | None]) -> None:
    conn.executemany(
        "DELETE FROM indexed_files WHERE file_path = ?",
        ((path,) for path, digest in updates.items() if digest is None),
    )
    conn.executemany(
        "INSERT INTO indexed_files VALUES (?, ?) "
        "ON CONFLICT(file_path) DO UPDATE SET digest = excluded.digest "
        "WHERE indexed_files.digest <> excluded.digest",
        ((path, digest) for path, digest in updates.items() if digest is not None),
    )


def get_index_state(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT payload FROM index_state WHERE id = 1").fetchone()
    return json.loads(row[0]) if row else {}


def set_index_state(conn: sqlite3.Connection, state: dict) -> None:
    conn.execute("INSERT OR REPLACE INTO index_state VALUES (1, ?)", (json.dumps(state),))


def query_decisions_for_line(conn: sqlite3.Connection, file_path: str, line: int) -> list[Decision]:
    """Return decisions bound to file:line only (strict line match)."""
    rows = conn.execute(
        "SELECT uid, content, reason, alternatives, status, source, source_ref, timestamp, "
        "author, file_path, line, constraints, confidence, category, tier FROM decisions "
        "WHERE file_path = ? AND line = ? "
        "ORDER BY timestamp DESC LIMIT 20",
        (file_path, line),
    ).fetchall()
    return [_row_to_decision(row) for row in rows]


def query_decisions_for_file(conn: sqlite3.Connection, file_path: str) -> list[Decision]:
    """Return decisions whose file_path equals this file (any line)."""
    prefix = file_path.replace("\\", "/")
    rows = conn.execute(
        "SELECT uid, content, reason, alternatives, status, source, source_ref, timestamp, "
        "author, file_path, line, constraints, confidence, category, tier FROM decisions "
        "WHERE file_path = ? "
        "ORDER BY timestamp DESC LIMIT 20",
        (prefix,),
    ).fetchall()
    return [_row_to_decision(row) for row in rows]


def query_decisions_for_dir(
    conn: sqlite3.Connection, file_path: str, limit: int = 5
) -> list[Decision]:
    """Return decisions recorded for the file's own directory.

    The directory fallback answers "which decisions does this area of the tree
    talk about". For a nested directory that is useful: `src/flask/` decisions
    plausibly concern a file in `src/flask/`.

    For a file at the repository root the answer is meaningless. The root is not a
    topic, so this used to return every root-level record: asking about `LICENSE`
    produced four decisions about a changelog entry, with `binding: dir` implying
    they were related. Nothing in the output distinguished that from a real match.

    Root-level files therefore get no directory fallback. A caller that wants the
    repository-wide picture has `decisions --timeline` for exactly that, and it
    says so.
    """
    path = file_path.replace("\\", "/")
    if "/" not in path:
        return []

    parent = path.rsplit("/", 1)[0]
    rows = conn.execute(
        "SELECT uid, content, reason, alternatives, status, source, source_ref, timestamp, "
        "author, file_path, line, constraints, confidence, category, tier FROM decisions "
        "WHERE file_path = ? OR substr(file_path, 1, length(?)) = ? "
        "ORDER BY timestamp DESC LIMIT ?",
        (parent, parent + "/", parent + "/", limit),
    ).fetchall()
    return [_row_to_decision(row) for row in rows]


def query_decisions_for_commit(conn: sqlite3.Connection, commit_sha: str) -> list[Decision]:
    """Return decisions whose source_ref mentions this commit sha."""
    if not commit_sha:
        return []
    short = commit_sha[:10]
    rows = conn.execute(
        "SELECT uid, content, reason, alternatives, status, source, source_ref, timestamp, "
        "author, file_path, line, constraints, confidence, category, tier FROM decisions "
        "WHERE source_ref LIKE ? OR source_ref LIKE ? "
        "ORDER BY timestamp DESC LIMIT 10",
        (f"%{commit_sha}%", f"%{short}%"),
    ).fetchall()
    return [_row_to_decision(row) for row in rows]


def query_decisions_for_file_links(
    conn: sqlite3.Connection, file_path: str, limit: int = 20
) -> list[Decision]:
    """Return decisions bound to any line of this file via decision_code_links.

    A governed ADR answers for the whole file it declares, including lines that no
    CodeNode covers (module docstrings, imports, blank lines between symbols).
    """
    rows = conn.execute(
        "SELECT DISTINCT d.uid, d.content, d.reason, d.alternatives, d.status, d.source, "
        "d.source_ref, d.timestamp, d.author, d.file_path, d.line, d.constraints, "
        "d.confidence, d.category, d.tier "
        "FROM decisions d "
        "JOIN decision_code_links l ON l.decision_uid = d.uid "
        "WHERE l.file_path = ? "
        "ORDER BY d.timestamp DESC LIMIT ?",
        (file_path, limit),
    ).fetchall()
    return [_row_to_decision(row) for row in rows]


def query_all_decisions(conn: sqlite3.Connection) -> list[Decision]:
    """Return all stored decisions."""
    rows = conn.execute(
        "SELECT uid, content, reason, alternatives, status, source, source_ref, timestamp, "
        "author, file_path, line, constraints, confidence, category, tier FROM decisions "
        "ORDER BY timestamp ASC"
    ).fetchall()
    return [_row_to_decision(row) for row in rows]


def _row_to_decision(row: tuple) -> Decision:
    """Map a decisions row to Decision.

    Rows from older schemas may miss `category` and `tier`; they are padded so
    an existing database keeps reading.
    """
    from codegraph.models import DecisionSource, DecisionStatus, DecisionTier

    items = list(row)
    while len(items) < 15:
        items.append(None)
    (
        uid,
        content,
        reason,
        alternatives,
        status,
        source,
        source_ref,
        timestamp,
        author,
        file_path,
        line,
        constraints,
        confidence,
        category,
        tier,
    ) = items[:15]
    status_val = status if status in DecisionStatus._value2member_map_ else "accepted"
    source_val = source if source in DecisionSource._value2member_map_ else "commit"
    tier_val = str(tier or DecisionTier.DECISION.value)
    if tier_val not in DecisionTier._value2member_map_:
        tier_val = DecisionTier.DECISION.value
    return Decision(
        uid=uid,
        content=content or "",
        reason=reason or "",
        alternatives=json.loads(alternatives or "[]"),
        status=DecisionStatus(status_val),
        source=DecisionSource(source_val),
        source_ref=source_ref or "",
        timestamp=datetime.fromisoformat(timestamp) if timestamp else datetime.fromtimestamp(0),
        author=author or "",
        file_path=file_path or "",
        line=line,
        constraints=json.loads(constraints or "[]"),
        confidence=float(confidence) if confidence is not None else 0.5,
        category=str(category or "design"),
        tier=DecisionTier(tier_val),
    )


def insert_decision_links(
    conn: sqlite3.Connection,
    links: list[tuple[str, str, str, int]],
    *,
    commit: bool = True,
) -> None:
    """Insert (decision_uid, node_uid, file_path, line) rows.

    The table is unique on (decision_uid, file_path, line), and a decision can
    legitimately reach two nodes that start on the same line — a class and its
    first method, for example. Keep the first row for a given line instead of
    letting the insert fail: one link is enough to answer "why" for that line.
    """
    if not links:
        return
    seen: set[tuple[str, str, int]] = set()
    rows: list[tuple[str, str, str, int]] = []
    for decision_uid, node_uid, file_path, line in links:
        key = (decision_uid, file_path, line)
        if key in seen:
            continue
        seen.add(key)
        rows.append((decision_uid, node_uid, file_path, line))
    conn.executemany(
        "INSERT INTO decision_code_links (decision_uid, node_uid, file_path, line) "
        "VALUES (?, ?, ?, ?)",
        rows,
    )
    if commit:
        conn.commit()


def query_decisions_for_line_links(
    conn: sqlite3.Connection, file_path: str, line: int
) -> list[Decision]:
    """Return decisions linked to a concrete file:line via decision_code_links."""
    rows = conn.execute(
        "SELECT d.uid, d.content, d.reason, d.alternatives, d.status, d.source, "
        "d.source_ref, d.timestamp, d.author, d.file_path, d.line, d.constraints, d.confidence, "
        "d.category, d.tier "
        "FROM decisions d "
        "JOIN decision_code_links l ON l.decision_uid = d.uid "
        "WHERE l.file_path = ? AND l.line = ? "
        "ORDER BY d.timestamp DESC LIMIT 20",
        (file_path, line),
    ).fetchall()
    return [_row_to_decision(row) for row in rows]


def query_decisions_for_node_lines(
    conn: sqlite3.Connection,
    file_path: str,
    line_start: int,
    line_end: int,
) -> list[Decision]:
    """Return decisions linked to any line inside a node range (line-level)."""
    rows = conn.execute(
        "SELECT DISTINCT d.uid, d.content, d.reason, d.alternatives, d.status, d.source, "
        "d.source_ref, d.timestamp, d.author, d.file_path, d.line, d.constraints, d.confidence, "
        "d.category, d.tier "
        "FROM decisions d "
        "JOIN decision_code_links l ON l.decision_uid = d.uid "
        "WHERE l.file_path = ? AND l.line >= ? AND l.line <= ? "
        "ORDER BY d.timestamp DESC LIMIT 20",
        (file_path, line_start, line_end),
    ).fetchall()
    return [_row_to_decision(row) for row in rows]


def query_decisions_at(
    conn: sqlite3.Connection, at_time: datetime, scope: str = ""
) -> list[Decision]:
    """Return decisions known at a timestamp, optionally filtered by file prefix.

    Uses decision.timestamp <= at_time (decisions are not retracted in MVP).
    """
    prefix = normalize_location_path(scope).rstrip("/")
    sql = (
        "SELECT uid, content, reason, alternatives, status, source, source_ref, timestamp, "
        "author, file_path, line, constraints, confidence, category, tier FROM decisions "
        "WHERE timestamp <= ? "
    )
    params: list[object] = [at_time.isoformat()]
    if prefix and prefix != ".":
        sql += "AND (file_path = ? OR substr(file_path, 1, length(?)) = ? OR file_path = '') "
        params.extend([prefix, prefix + "/", prefix + "/"])
    sql += "ORDER BY timestamp ASC"
    return [_row_to_decision(row) for row in conn.execute(sql, params).fetchall()]


def link_decision_to_lines(
    conn: sqlite3.Connection,
    decision_uid: str,
    node_uid: str,
    file_path: str,
    lines: list[int],
    commit_sha: str = "",
) -> None:
    """Insert decision->line links, ignoring duplicate (uid, file, line) keys."""
    if not lines:
        return
    rows = [
        (decision_uid, node_uid, file_path.replace("\\", "/"), int(ln), commit_sha)
        for ln in lines
        if ln and ln > 0
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO decision_code_links "
        "(decision_uid, node_uid, file_path, line, commit_sha) VALUES (?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()


def find_nodes_containing_lines(
    conn: sqlite3.Connection, file_path: str, lines: list[int]
) -> list[str]:
    """Return distinct node uids whose range covers any of the given lines."""
    if not lines:
        return []
    path = file_path.replace("\\", "/")
    seen: list[str] = []
    for ln in lines:
        rows = conn.execute(
            "SELECT DISTINCT uid FROM nodes "
            "WHERE file_path = ? AND line_start <= ? AND line_end >= ? "
            "ORDER BY (line_end - line_start) ASC LIMIT 5",
            (path, ln, ln),
        ).fetchall()
        for (uid,) in rows:
            if uid not in seen:
                seen.append(uid)
    return seen
