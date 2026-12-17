"""codegraph conflicts: detect contradictory accepted decisions."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from codegraph.decisions.conflicts import detect_all
from codegraph.i18n import help_text
from codegraph.models import (
    Conflict,
    Decision,
    DecisionStatus,
    normalize_location_path,
    select_decisions,
)
from codegraph.storage import connect, find_db, scope_matches, scoped_decisions

console = Console()

TYPE_LABEL = {
    "opposite": "OPPOSITE",
    "supersede": "SUPERSEDE",
    "temporal": "TEMPORAL",
}


def filter_scope(decisions: list[Decision], scope: str) -> list[Decision]:
    """Keep decisions whose file_path matches the scope prefix."""
    prefix = normalize_location_path(scope).strip("/")
    out: list[Decision] = []
    for d in decisions:
        if d.status != DecisionStatus.ACCEPTED:
            continue
        path = normalize_location_path(d.file_path or "").replace("\\", "/")
        if not prefix or prefix == ".":
            out.append(d)
        elif path and scope_matches(path, prefix):
            out.append(d)
    return out


def load_decisions(*, include_events: bool = False, scope: str = ".") -> list[Decision]:
    """Load records from the local graph database, decisions only by default.

    Detecting contradictions between commit subjects is noise, so event-tier
    records are skipped unless explicitly requested.
    """
    return select_decisions(_load_all(scope), include_events=include_events)


def _load_all(scope: str) -> list[Decision]:
    """Load every stored record."""
    db = find_db(Path.cwd())
    if db is None:
        return []
    conn = connect(db)
    try:
        return scoped_decisions(conn, scope)
    finally:
        conn.close()


def _clip(text: str, n: int = 40) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def render_table(conflicts: list[Conflict], scope: str) -> None:
    """Render conflicts table + summary."""
    if not conflicts:
        console.print(f"[bold green]No conflicts detected[/] in scope={scope}")
        return

    table = Table(title=f"Decision conflicts · --scope {scope}")
    table.add_column("Type", style="cyan", no_wrap=True)
    table.add_column("Decision A", overflow="fold")
    table.add_column("Decision B", overflow="fold")
    table.add_column("Location", style="dim")

    by_type: dict[str, int] = {}
    for c in conflicts:
        by_type[c.type] = by_type.get(c.type, 0) + 1
        table.add_row(
            TYPE_LABEL.get(c.type, c.type),
            _clip(c.decision_a.content),
            _clip(c.decision_b.content),
            c.location,
        )
    console.print(table)
    parts = [f"{by_type.get(k, 0)} {k}" for k in ("opposite", "supersede", "temporal")]
    console.print(f"\nSummary: {len(conflicts)} total · " + " · ".join(parts))


def render_json(conflicts: list[Conflict], scope: str) -> None:
    """Render conflicts as JSON."""
    by_type: dict[str, int] = {}
    for c in conflicts:
        by_type[c.type] = by_type.get(c.type, 0) + 1
    payload = {
        "scope": scope,
        "conflicts": [
            {
                "type": c.type,
                "decision_a": {
                    "uid": c.decision_a.uid,
                    "content": c.decision_a.content,
                    "source_ref": c.decision_a.source_ref,
                    "file_path": c.decision_a.file_path,
                    "status": c.decision_a.status.value,
                },
                "decision_b": {
                    "uid": c.decision_b.uid,
                    "content": c.decision_b.content,
                    "source_ref": c.decision_b.source_ref,
                    "file_path": c.decision_b.file_path,
                    "status": c.decision_b.status.value,
                },
                "location": c.location,
                "matched_words": c.matched_words,
                "explanation": c.explanation,
                "confidence": getattr(c, "confidence", 1.0),
            }
            for c in conflicts
        ],
        "summary": {"total": len(conflicts), "by_type": by_type},
    }
    console.print_json(json.dumps(payload, ensure_ascii=False))


def conflicts_command(
    scope: str = typer.Option(
        ".",
        "--scope",
        help=help_text("Path scope, e.g. docs/adr", "路径范围，例如 docs/adr"),
        metavar="PATH",
    ),
    format: str = typer.Option(
        "table",
        "--format",
        help=help_text("table | json", "table | json"),
        metavar="FMT",
    ),
) -> None:
    """Detect contradictory accepted decisions in a scope."""
    if format not in {"table", "json"}:
        console.print("[bold red]Invalid argument[/] --format must be table or json")
        raise typer.Exit(code=2)

    decisions = [d for d in load_decisions(scope=scope) if d.status is DecisionStatus.ACCEPTED]
    conflicts = detect_all(decisions)
    if format == "json":
        render_json(conflicts, scope)
    else:
        render_table(conflicts, scope)


app = typer.Typer(help="Detect contradictory accepted decisions")

if __name__ == "__main__":
    app()
