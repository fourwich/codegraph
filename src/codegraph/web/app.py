"""FastAPI app serving the CodeGraph web UI and JSON APIs."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse

from codegraph import __version__
from codegraph.commands.graph import DateError, local_day_end, parse_date
from codegraph.commands.why import query_why
from codegraph.models import decision_to_dict, normalize_location_path, select_decisions
from codegraph.storage import (
    connect,
    count_edges_at,
    db_path_for_root,
    find_db,
    list_edges_at,
    query_nodes_at,
    scope_matches,
    scoped_decisions,
)

STATIC_DIR = Path(__file__).parent / "static"


def _sqlite_path() -> Path:
    return find_db() or db_path_for_root(Path.cwd())


def _load_graph_sqlite(at: datetime, scope: str) -> dict[str, Any]:
    """Load nodes/edges/decisions valid at a timestamp, filtered by scope.

    The scope is never widened behind the caller's back: an empty result means
    "nothing in this scope", and the stats describe exactly what came back.
    """
    db_path = _sqlite_path()
    if not db_path.exists():
        return {"nodes": [], "edges": [], "decisions": [], "links": [], "stats": _empty_stats(),
                "scope": normalize_location_path(scope) or "."}
    prefix = normalize_location_path(scope).rstrip("/")
    conn = connect(db_path)
    try:
        conn.execute("BEGIN")
        nodes = query_nodes_at(conn, at, prefix)
        edge_count = count_edges_at(conn, at, prefix)
        edges = list_edges_at(conn, at, prefix, limit=400)
        decisions = select_decisions(scoped_decisions(conn, prefix, at))
        decision_ids = {d.uid for d in decisions[:50]}
        lineages = {n.lineage or n.uid: n.uid for n in nodes}
        links = [
            {"decision_uid": uid, "node_uid": lineages[lineage]}
            for uid, lineage in conn.execute(
                "SELECT DISTINCT l.decision_uid, COALESCE(NULLIF(n.lineage, ''), n.uid) "
                "FROM decision_code_links l JOIN nodes n ON n.uid = l.node_uid"
            )
            if uid in decision_ids and lineage in lineages
        ]
        return {
            "nodes": [_node_json(n) for n in nodes],
            "edges": edges,
            "decisions": [decision_to_dict(d) for d in decisions[:50]],
            "links": links,
            "stats": {
                "nodes": len(nodes),
                "edges": edge_count,
                "decisions": len(decisions),
            },
            "scope": prefix or ".",
        }
    finally:
        conn.close()


def _empty_stats() -> dict[str, int]:
    return {"nodes": 0, "edges": 0, "decisions": 0}


def _node_json(node: Any) -> dict[str, Any]:
    valid_from = getattr(node, "valid_from", None)
    valid_to = getattr(node, "valid_to", None)
    return {
        "uid": node.uid,
        "kind": node.kind,
        "name": node.name,
        "file_path": node.file_path,
        "line_start": node.line_start,
        "line_end": node.line_end,
        "language": node.language,
        "commit_sha": getattr(node, "commit_sha", ""),
        "valid_from": valid_from.isoformat() if valid_from else None,
        "valid_to": valid_to.isoformat() if valid_to else None,
    }


def create_app() -> FastAPI:
    """Build the FastAPI application."""
    app = FastAPI(title="CodeGraph", version=__version__)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        """Liveness probe."""
        return {"status": "ok"}

    @app.get("/")
    def index() -> FileResponse:
        """Serve the single-page UI."""
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/static/{path:path}")
    def static_files(path: str) -> FileResponse:
        """Serve CSS/JS assets."""
        target = (STATIC_DIR / path).resolve()
        if not target.is_relative_to(STATIC_DIR.resolve()):
            raise HTTPException(status_code=404, detail="Not found")
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(target)

    @app.get("/api/graph")
    def api_graph(
        at: str = Query(default=""),
        scope: str = Query(default="."),
    ) -> JSONResponse:
        """Return graph payload valid at a date."""
        return JSONResponse(_load_graph_sqlite(_parse_date(at), scope))

    @app.get("/api/why")
    def api_why(
        file: str = Query(...),
        line: int = Query(..., ge=1),
        at: str = Query(default=""),
    ) -> JSONResponse:
        path = normalize_location_path(file)
        result = query_why(_sqlite_path(), path, line, at=_parse_date(at) if at.strip() else None)
        return JSONResponse(result.payload(path, line))

    @app.get("/api/decisions")
    def api_decisions(
        file: str = Query(default=""),
    ) -> JSONResponse:
        """Return decision timeline for a file or all decisions."""
        db_path = _sqlite_path()
        decisions = []
        if db_path.exists():
            conn = connect(db_path)
            try:
                decisions = select_decisions(
                    scoped_decisions(conn, file, datetime.now(timezone.utc))
                )
            finally:
                conn.close()
        return JSONResponse({"decisions": [decision_to_dict(d) for d in decisions]})

    @app.get("/api/timeline")
    def api_timeline(
        scope: str = Query(default="."),
    ) -> JSONResponse:
        """Return commit-ish date ticks for the time slider."""
        return JSONResponse({"ticks": _timeline_sqlite(scope)})

    return app


def _parse_date(raw: str) -> datetime:
    """Parse YYYY-MM-DD or default to now (end-of-day inclusive)."""
    value = (raw or "").strip()
    if not value:
        return datetime.now(timezone.utc)
    try:
        return local_day_end(parse_date(value))
    except DateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _timeline_sqlite(scope: str) -> list[str]:
    """Return the distinct dates that have node versions inside the scope."""
    db_path = _sqlite_path()
    if not db_path.exists():
        return []
    prefix = normalize_location_path(scope).rstrip("/")
    conn = connect(db_path)
    try:
        times = {stamp for path, stamp in conn.execute(
            "SELECT DISTINCT file_path, valid_from FROM nodes WHERE valid_from IS NOT NULL "
            "UNION SELECT DISTINCT file_path, valid_to FROM nodes WHERE valid_to IS NOT NULL"
        ) if scope_matches(path, prefix)}
        dates = {datetime.fromisoformat(stamp).astimezone().date().isoformat() for stamp in times}
        return sorted(dates)
    finally:
        conn.close()




app = create_app()
