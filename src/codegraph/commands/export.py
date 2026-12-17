"""codegraph export: write an AI-agent context pack."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import typer
from rich.console import Console

from codegraph.i18n import help_text
from codegraph.models import CodeNode, Decision, select_decisions
from codegraph.storage import (
    connect,
    find_db,
    query_decisions_for_file,
    query_decisions_for_file_links,
    query_nodes_at,
    scoped_decisions,
    symbol_decisions,
)

console = Console()


def _decision_lines(decision: Decision) -> list[str]:
    lines = [f"- {decision.content}"]
    if decision.reason:
        lines.append(f"  Reason: {decision.reason}")
    lines.append(f"  Source: {decision.source_ref or decision.source.value}")
    lines.append(f"  Status: {decision.status.value}")
    return lines


def build_context_markdown(
    conn: sqlite3.Connection | None, scope: str, now: datetime
) -> tuple[str, int, int]:
    lines = ["# CodeGraph Context Pack", f"Generated: {now.isoformat()}", f"Scope: {scope}", ""]
    nodes = query_nodes_at(conn, now, scope) if conn else []
    decisions = select_decisions(scoped_decisions(conn, scope, now)) if conn else []
    decision_ids = {d.uid for d in decisions}
    by_file: dict[str, list[CodeNode]] = {}
    for node in nodes:
        by_file.setdefault(node.file_path, []).append(node)
    if conn is not None:
        for path, file_nodes in by_file.items():
            lines.extend([f"## {path}", ""])
            matching: set[str] = set()
            for node in file_nodes[:30]:
                lines.append(f"### {node.name} (lines {node.line_start}-{node.line_end})")
                linked = select_decisions(symbol_decisions(conn, node, now))
                for decision in linked[:3]:
                    matching.add(decision.uid)
                    lines.extend(_decision_lines(decision))
                lines.append("")
            background = {
                d.uid: d for d in select_decisions(
                    query_decisions_for_file_links(conn, path)
                    + query_decisions_for_file(conn, path)
                ) if d.uid not in matching and d.uid in decision_ids
            }
            if background:
                lines.append("File context")
                for decision in list(background.values())[:5]:
                    lines.extend(_decision_lines(decision))
                lines.append("")
    lines.extend(["Paste this into Cursor/Claude/Copilot before editing these files.", ""])
    return "\n".join(lines), len(nodes), len(decisions)


def export_command(
    for_ai: bool = typer.Option(
        False,
        "--for-ai",
        help=help_text("Write an AI-agent context pack", "写出给 AI 代理读的上下文包"),
    ),
    scope: str = typer.Option(
        ".",
        "--scope",
        help=help_text("Path scope, e.g. src or src/auth", "路径范围，例如 src 或 src/auth"),
        metavar="PATH",
    ),
    output: Path = typer.Option(
        Path(".codegraph/context.md"),
        "--output",
        help=help_text("Output markdown path", "输出的 markdown 路径"),
        metavar="PATH",
    ),
) -> None:
    """Export graph + decisions as an AI context pack.

    Args:
        for_ai: Must be true to write the pack (explicit intent).
        scope: Path prefix scope.
        output: Destination markdown file.
    """
    if not for_ai:
        console.print("[bold red]Invalid argument[/] Use --for-ai to export a context pack")
        raise typer.Exit(code=2)

    db = find_db()
    conn = connect(db) if db is not None else None
    try:
        if conn is not None:
            conn.execute("BEGIN")
        text, nodes, decisions = build_context_markdown(conn, scope, datetime.now(timezone.utc))
    finally:
        if conn is not None:
            conn.close()
    output = output.expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")
    console.print(f"[bold green]Context pack written[/] {output}")
    console.print(f"  · CodeNodes: [bold]{nodes}[/]")
    console.print(f"  · Decisions: [bold]{decisions}[/]")
    console.print("[dim]Paste this into Cursor/Claude/Copilot before editing these files.[/]")


app = typer.Typer(help="Export an AI-agent context pack")

if __name__ == "__main__":
    app()
