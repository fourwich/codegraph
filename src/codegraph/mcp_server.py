"""Read an indexed repository over the Model Context Protocol."""

from __future__ import annotations

import argparse
from contextlib import closing
from pathlib import Path
from typing import Any

from codegraph.commands.graph import load_snapshot_sqlite, parse_date
from codegraph.commands.why import _describe_evidence, _resolve_location, query_why
from codegraph.i18n import t
from codegraph.models import decision_to_dict, select_decisions
from codegraph.storage import connect, find_db, scoped_decisions


def create_server(root: Path):
    from mcp.server.fastmcp import FastMCP

    root = root.resolve()
    server = FastMCP("CodeGraph")

    @server.tool()
    def why(location: str, include_events: bool = False) -> dict[str, Any]:
        """Read the decisions behind a repo-relative path:line or unique symbol."""
        db = find_db(root)
        if db is None:
            return {
                "indexed": False, "node": None, "decisions": [], "related": [],
                "binding": "none", "evidence": [], "error": t("empty.no_index"),
            }
        repo = db.parent.parent
        _, path, line, node = _resolve_location(location, repo)
        if not (repo / path).resolve().is_relative_to(repo):
            raise ValueError("Use a location inside the indexed repository")
        result = query_why(db, path, line, node=node, include_events=include_events)
        return {
            **result.payload(path, line),
            "indexed": result.indexed,
            "evidence": _describe_evidence(result),
        }

    @server.tool()
    def list_decisions(scope: str = ".", limit: int = 20) -> dict[str, Any]:
        """List recent design decisions recorded in, or linked to, a path scope."""
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        db = find_db(root)
        if db is None:
            return {"count": 0, "decisions": [], "indexed": False}
        with closing(connect(db)) as conn:
            decisions = select_decisions(scoped_decisions(conn, scope))
        return {
            "count": len(decisions), "indexed": True,
            "decisions": [decision_to_dict(d) for d in list(reversed(decisions))[:limit]],
        }

    @server.tool()
    def snapshot(at: str, scope: str = ".") -> dict[str, Any]:
        """Summarize the code graph and relevant decisions as of a local YYYY-MM-DD date."""
        day = parse_date(at)
        db = find_db(root)
        if db is None:
            return {"indexed": False, "nodes": 0, "edges": 0, "decisions": 0, "symbols": []}
        nodes, edges, decisions, symbols, _ = load_snapshot_sqlite(db.parent.parent, day, scope)
        return {
            "indexed": True, "nodes": nodes, "edges": edges,
            "decisions": decisions, "symbols": symbols,
        }

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path.cwd(), help="Indexed repository directory"
    )
    args = parser.parse_args()
    try:
        server = create_server(args.root)
    except ModuleNotFoundError as exc:
        if exc.name != "mcp":
            raise
        parser.exit(1, 'Install the MCP extra with pip install "codegraphx[mcp]"\n')
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
