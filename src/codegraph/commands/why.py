"""codegraph why: decision provenance for a source location."""

from __future__ import annotations

import os
import re
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from codegraph.i18n import help_text, is_chinese, t
from codegraph.models import (
    CodeNode,
    Decision,
    decision_to_dict,
    node_to_dict,
    normalize_location_path,
    select_decisions,
)
from codegraph.storage import (
    connect,
    db_path_for_root,
    find_db,
    find_node_at_line,
    find_nodes_by_name,
    get_index_state,
    indexed_file_digest,
    query_decisions_for_commit,
    query_decisions_for_dir,
    query_decisions_for_file,
    query_decisions_for_file_links,
    query_decisions_for_line,
    scoped_decisions,
    source_fingerprint,
    symbol_decisions,
)
from codegraph.translate import MACHINE_MARK, Translator

_TRANSLATOR: Translator | None = None

console = Console()

LOCATION_RE = re.compile(r"^(?P<file>.+):(?P<line>\d+)$")


class LocationError(ValueError):
    """User-supplied file:line is invalid."""


def _resolve_db(root: Path | None = None, file_path: str = "") -> Path:
    """Resolve a query to one database before converting paths."""
    path = Path(file_path)
    if root is not None:
        return find_db(root) or db_path_for_root(root)
    if file_path and path.is_absolute():
        found = find_db(path.parent)
        if found is not None:
            return found
        cwd = Path.cwd()
        return db_path_for_root(cwd if path.resolve().is_relative_to(cwd) else path.parent)
    if file_path:
        found = find_db((Path.cwd() / path).parent)
        if found is not None:
            return found
    return find_db() or db_path_for_root(Path.cwd())


def normalize_user_path(raw: str, root: Path | None = None) -> str:
    path = Path(raw)
    if path.is_absolute():
        base = root or _resolve_db(file_path=raw).parent.parent
        try:
            return path.resolve().relative_to(base.resolve()).as_posix()
        except ValueError as exc:
            raise LocationError(f"Path is outside the indexed repository: {raw}") from exc
    if root is not None and (Path.cwd() / path).is_file():
        try:
            return (Path.cwd() / path).resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass
    return normalize_location_path(raw)


class AmbiguousSymbol(LocationError):
    def __init__(self, name: str, candidates: list[CodeNode]) -> None:
        self.candidates = [f"{n.file_path}:{n.line_start}" for n in candidates]
        values = ", ".join(dict.fromkeys(self.candidates))
        super().__init__(f"'{name}' has multiple definitions. Query a path:line: {values}")


def _resolve_location(
    raw: str, root: Path | None = None
) -> tuple[Path, str, int, CodeNode | None]:
    value = raw.strip()
    if not value:
        raise LocationError("Location cannot be empty. Use the form src/main.py:42")
    match = LOCATION_RE.match(value)
    if match:
        line = int(match.group("line"))
        if line < 1:
            raise LocationError(f"Line number must be >= 1, got: {line}")
        raw_path = match.group("file")
        db = _resolve_db(root, raw_path)
        path = normalize_user_path(raw_path, db.parent.parent if not root else None)
        if root and Path(raw_path).is_absolute():
            path = normalize_user_path(raw_path, db.parent.parent)
        return db, path, line, None

    db = _resolve_db(root)
    if db.is_file():
        with closing(connect(db)) as conn:
            nodes = find_nodes_by_name(conn, value)
        if len(nodes) > 1:
            raise AmbiguousSymbol(value, nodes)
        if nodes:
            node = nodes[0]
            return db, node.file_path, node.line_start, node

    hint = _near_miss_hint(value, root=root)
    raise LocationError(
        f"Cannot parse location '{raw}'. Expected path:line (src/main.py:42) "
        "or an indexed symbol name."
        + (f" Did you mean: {hint}?" if hint else "")
        + " Run `codegraph index .` first if the repository has no graph yet."
    )


def parse_location(raw: str, root: Path | None = None) -> tuple[str, int]:
    """Resolve a path or a unique symbol to a repo-relative location."""
    _, file_path, line, _ = _resolve_location(raw, root)
    return file_path, line


def _near_miss_hint(name: str, limit: int = 3, *, root: Path | None = None) -> str:
    """Return up to `limit` indexed symbol names close to `name`, or an empty string.

    A substring match in either direction covers both mistakes that matter: a
    truncated name (`insert` for `insert_nodes`) and an over-qualified one
    (`storage.insert_nodes`). Case-insensitive, because the caller typed it from
    memory rather than from a listing.
    """
    db_path = _resolve_db(root)
    if not db_path.is_file():
        return ""
    needle = name.rsplit(".", 1)[-1].strip().lower()
    if len(needle) < 3:
        return ""
    try:
        conn = connect(db_path)
    except sqlite3.Error:
        return ""
    try:
        rows = conn.execute(
            "SELECT DISTINCT name FROM nodes WHERE (valid_to IS NULL OR valid_to >= ?) "
            "AND (lower(name) LIKE ? OR ? LIKE '%' || lower(name) || '%') "
            "AND length(name) >= 3 "
            # A name the query starts with is what the caller meant; a name that merely
            # contains the query is a weaker guess.
            "ORDER BY (lower(name) LIKE ?) DESC, abs(length(name) - ?) ASC, name "
            "LIMIT ?",
            (
                datetime.now(timezone.utc).isoformat(),
                f"%{needle}%",
                needle,
                f"{needle}%",
                len(needle),
                limit,
            ),
        ).fetchall()
    finally:
        conn.close()
    return ", ".join(row[0] for row in rows if row[0])


def _level_key(level: str) -> str:
    """Map a `binding` value to its query-summary message key.

    The value itself stays English in JSON; only the sentence that mentions it is
    translated.
    """
    return level if level in {"line", "file", "dir", "commit"} else "line"

def _current_stdout_encodes(text: str) -> bool:
    """True when the active stdout encoding can represent text."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def format_status_label(status_value: str) -> str:
    """Map decision status to a short label, degrading to ASCII when needed.

    Three axes vary independently: the status word (translated), the symbol (only when
    the console can encode it), and the ASCII fallback for consoles that cannot. The
    status value itself stays English everywhere else, so a script reading JSON sees the
    same token in every locale.
    """
    symbols = {
        "accepted": "✅",
        "superseded": "🔁",
        "rejected": "⛔",
    }
    keys = {
        "accepted": "status.active",
        "superseded": "status.superseded",
        "rejected": "status.rejected",
    }
    key = keys.get(status_value)
    word = t(key) if key is not None else status_value
    symbol = symbols.get(status_value, "")

    if symbol and _current_stdout_encodes(f"{symbol} {word}"):
        return f"{symbol} {word}"
    if _current_stdout_encodes(word):
        return word
    # A console that cannot encode the translation falls back to the English token.
    return status_value.upper()


def format_confidence(confidence: float) -> str:
    """Format 0-1 confidence as stars and percent."""
    percent = int(round(confidence * 100))
    stars = "★" * int(round(confidence * 5)) + "☆" * (5 - int(round(confidence * 5)))
    return f"{stars}  {percent}%"


@dataclass
class WhyResult:
    node: CodeNode | None = None
    decisions: list[Decision] = field(default_factory=list)
    related: list[Decision] = field(default_factory=list)
    binding: str = "none"
    indexed: bool = False
    hidden: int = 0
    stale: bool = False

    def payload(self, path: str, line: int) -> dict:
        value = {
            "file": path,
            "line": line,
            "node": node_to_dict(self.node) if self.node else None,
            "decisions": [decision_to_dict(d) for d in self.decisions[:10]],
            "binding": self.binding,
            "related": [decision_to_dict(d) for d in self.related],
        }
        if self.stale:
            value.update(stale=True, error=t("empty.stale_index"))
        return value


def _source_changed(
    conn: sqlite3.Connection, root: Path, path: str, node: CodeNode | None
) -> bool:
    digest = indexed_file_digest(conn, path)
    if digest is None:
        # Older indexes do not contain file fingerprints. Reindex to verify a hit.
        return node is not None and bool(node.commit_sha or get_index_state(conn))
    file = root / path
    try:
        if not file.resolve().is_relative_to(root.resolve()):
            return True
        disk = file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    return source_fingerprint(disk) != digest


def query_why(
    db: Path,
    path: str,
    line: int,
    *,
    at: datetime | None = None,
    node: CodeNode | None = None,
    include_events: bool = False,
    include_dependency: bool = False,
) -> WhyResult:
    """Query a single index consistently across the CLI and API."""
    if not db.is_file():
        return WhyResult()
    with closing(connect(db)) as conn:
        conn.execute("BEGIN")
        if not conn.execute(
            "SELECT EXISTS(SELECT 1 FROM nodes) OR EXISTS(SELECT 1 FROM decisions) "
            "OR EXISTS(SELECT 1 FROM index_state)"
        ).fetchone()[0]:
            return WhyResult()
        instant = at or datetime.now(timezone.utc)

        def visible(rows: list[Decision]) -> list[Decision]:
            return select_decisions(
                [
                    d for d in rows
                    if (d.timestamp if d.timestamp.tzinfo else
                        d.timestamp.replace(tzinfo=timezone.utc)) <= instant
                ],
                include_events=include_events, include_dependency=include_dependency,
            )

        node = node or find_node_at_line(conn, path, line, instant)
        if at is None and _source_changed(conn, db.parent.parent, path, node):
            return WhyResult(indexed=True, stale=True)
        direct = symbol_decisions(conn, node, instant) if node else []
        direct.extend(
            d for d in query_decisions_for_line(conn, path, line)
            if not d.source_ref.startswith("commit ")
        )
        unique = list({d.uid: d for d in direct}.values())
        decisions = visible(unique)
        if decisions:
            return WhyResult(node=node, decisions=decisions, binding="line", indexed=True)

        file_context = query_decisions_for_file_links(conn, path)
        file_context.extend(query_decisions_for_file(conn, path))
        groups = [
            ("file", file_context),
            ("commit", query_decisions_for_commit(conn, node.commit_sha) if node else []),
            ("dir", query_decisions_for_dir(conn, path, limit=20)),
        ]
        for binding, records in groups:
            related = visible(list({d.uid: d for d in records}.values()))
            if related:
                return WhyResult(node=node, related=related[:5], binding=binding,
                                 indexed=True, hidden=len(unique))
        return WhyResult(node=node, indexed=True, hidden=len(unique))


def _parse_ts(value: object) -> datetime:
    """Parse an ISO timestamp or fall back to now."""
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def render_code_node_header(node: CodeNode) -> None:
    """Render the hit CodeNode summary at the top of the card."""
    valid_to = (
        node.valid_to.date().isoformat() if node.valid_to else t("node.current")
    )
    panel = Panel(
        Text(
            f"  {t('node.kind')}: {node.kind}    {t('node.name')}: {node.name}\n"
            f"  {t('node.range')}: {node.file_path}:{node.line_start}-{node.line_end}\n"
            f"  {t('node.language')}: {node.language}\n"
            f"  {t('node.valid')}: {node.valid_from.date().isoformat()} → {valid_to}\n"
            f"  {t('node.commit')}: {node.commit_sha or t('node.na')}",
            style="cyan",
        ),
        title=f"[bold]{t('card.matched_node')}[/]",
        border_style="cyan",
        padding=(0, 2),
    )
    console.print(panel)


def decision_title(decision: Decision, index: int = 1) -> str:
    """Build a human-readable panel title (never leak internal uids)."""
    snippet = " ".join((decision.content or "").split())
    if snippet:
        snippet = snippet[:40] + ("…" if len(snippet) > 40 else "")
        return f"{t('card.decision')} #{index}: {snippet}"
    ref = (decision.source_ref or "").split()[-1] if decision.source_ref else ""
    return f"Decision #{index}" + (f" · {ref}" if ref else "")



def _append_translation(body: Text, original: str) -> None:
    """Append a machine translation beneath `original`, or nothing.

    The original is the record and stays authoritative. A translation is prefixed and
    dimmed so a reader can see at a glance that these are not the project's words; when
    no local model is available nothing is appended, which is the honest outcome.
    """
    if not is_chinese() or not original.strip():
        return
    translated = _translator().translate(original)
    if not translated:
        return
    body.append(f"  [dim]{MACHINE_MARK}：{translated}[/]\n")


def _translator() -> Translator:
    """Return the process-wide translator, honouring `CODEGRAPH_TRANSLATE_MODEL`."""
    global _TRANSLATOR
    if _TRANSLATOR is None:
        model = os.environ.get("CODEGRAPH_TRANSLATE_MODEL", "qwen2.5:3b").strip()
        _TRANSLATOR = Translator(model=model or "qwen2.5:3b")
    return _TRANSLATOR


def build_decision_panel(
    decision: Decision, file_path: str, line: int, level: str = "line", index: int = 1
) -> Panel:
    """Render one decision as a Rich Panel card."""
    body = Text()
    body.append(f"[{t('card.location')}]\n", style="bold cyan")
    body.append(f"  {file_path}:{line}\n")
    if level in {"file", "commit", "dir"}:
        body.append(
            f"  binding: {t(f'query.{_level_key(level)}')}\n", style="dim"
        )
    body.append(f"[{t('card.decision')}]\n", style="bold yellow")
    body.append(f"  {decision.content}\n")
    _append_translation(body, decision.content)
    body.append(f"[{t('card.reason')}]\n", style="bold yellow")
    reason = (decision.reason or "").strip()
    if not reason or reason == decision.content:
        body.append(f"  {t('card.not_recorded')}\n")
    else:
        body.append(f"  {reason}\n")
        _append_translation(body, reason)
    body.append(f"[{t('card.alternatives')}]\n", style="bold yellow")
    if decision.alternatives:
        for item in decision.alternatives:
            body.append(f"  · {item}\n")
    else:
        body.append(f"  {t('card.none')}\n")
    body.append(f"[{t('card.source')}]\n", style="bold yellow")
    body.append(f"  {decision.source.value} · {decision.source_ref}\n")
    body.append(
        f"  author: {decision.author or 'unknown'} · "
        f"date: {decision.timestamp.date().isoformat()}\n"
    )
    body.append(f"[{t('card.status')}]\n", style="bold yellow")
    body.append(f"  {format_status_label(decision.status.value)}\n")
    body.append(f"[{t('card.constraints')}]\n", style="bold yellow")
    if decision.constraints:
        for item in decision.constraints:
            body.append(f"  · {item}\n")
    else:
        body.append("  (none)\n")
    body.append("[Confidence]\n", style="bold yellow")
    body.append(f"  {format_confidence(decision.confidence)}\n")
    return Panel(
        body,
        title=f"[bold]{decision_title(decision, index)}[/]",
        border_style="yellow",
        padding=(1, 2),
    )


def render_decision_card(
    file_path: str, line: int, decisions: list[Decision], level: str = "line"
) -> None:
    """Render decision cards for a location.

    Args:
        file_path: Queried file.
        line: Queried line.
        decisions: Decisions to show.
        level: Binding strength — line / file / commit / dir / none.
    """
    # The sentence is prose, so it is translated; `level` itself stays an English
    # binding value everywhere else (JSON, the card header).
    tag = t(f"query.{_level_key(level)}")
    console.print(
        f"[bold cyan]{t('query.label')}[/] {file_path}:{line} → "
        f"[bold]{len(decisions)}[/] {tag}\n"
    )
    for i, decision in enumerate(decisions[:5], start=1):
        panel = build_decision_panel(decision, file_path, line, level=level, index=i)
        console.print(panel)


def render_not_found(
    file_path: str,
    line: int | None = None,
    hidden_records: int = 0,
    related: list[Decision] | None = None,
) -> None:
    """Render the empty-result hint.

    Args:
        file_path: Queried file.
        line: Queried line, when known.
        hidden_records: Records that exist but were filtered out by the tier
            and category defaults.
        related: Decisions bound to this file but not to this line. Showing them
            turns "nothing here" into an answer for files governed by an ADR.
    """
    location = f"{file_path}:{line}" if line is not None else file_path
    console.print(f"[bold yellow]{t('empty.no_decision')}[/]")
    if related:
        console.print("[dim]Related context for this location:[/]")
        for item in related:
            text = item.content if len(item.content) <= 74 else item.content[:71] + "..."
            console.print(f"  [cyan]{text}[/]")
            console.print(f"[dim]    source: {item.source_ref}[/]")
        console.print("[dim]  codegraph decisions --timeline   # all decisions[/]")
        return
    if hidden_records:
        console.print(
            f"[dim]{hidden_records} history record(s) exist for {location} "
            "but are not decisions.[/]"
        )
        console.print("[dim]  Add --include-events (and --include-dependency) to see them.[/]")
        return
    console.print(f"[dim]No Decision bound to {location}. Try:[/]")
    console.print("[dim]  codegraph index <repo> --depth 50   # build the graph first[/]")
    console.print("[dim]  codegraph decisions --file <path> --timeline[/]")


def _describe_evidence(result: WhyResult) -> list[dict]:
    evidence = []
    for decision in result.decisions[:10] or result.related:
        if result.binding != "line":
            kind = f"{result.binding}_context"
        elif decision.source_ref.startswith("commit "):
            kind = "commit_diff"
        elif decision.source.value == "adr":
            kind = "adr_reference"
        elif decision.source.value == "comment":
            kind = "document_reference"
        else:
            kind = "recorded_location"
        evidence.append({
            "decision_uid": decision.uid,
            "kind": kind,
            "source_ref": decision.source_ref,
            "source_path": decision.file_path,
            "source_line": decision.line,
            "node_uid": result.node.uid if result.binding == "line" and result.node else None,
        })
    return evidence


def why_command(
    location: str,
    as_json: bool = typer.Option(
        False,
        "--json",
        help=help_text("Emit machine-readable JSON instead of Rich cards", "输出 JSON 而非卡片"),
    ),
    include_dependency: bool = typer.Option(
        False,
        "--include-dependency",
        help=help_text("Include dependency bumps (hidden)", "含依赖升级（默认隐藏）"),
    ),
    include_events: bool = typer.Option(
        False,
        "--include-events",
        help=help_text(
            "Include event records (plain history: commit subjects, changelog lines)",
            "包含事件记录（纯历史：提交标题、变更日志行）",
        ),
    ),
    explain: bool = typer.Option(False, "--explain", help="Show the evidence used to match"),
    root: str = typer.Option(
        "",
        "--root",
        help=help_text(
            "Repository root; needed to query a symbol from outside its repo",
            "仓库根目录；在仓库外按符号查询时指定",
        ),
    ),
) -> None:
    """Query decision cards for a source location.

    Args:
        location: Location string like `src/auth/session.ts:42`.
        as_json: Output JSON for editor extensions.
    """
    import json as jsonlib

    try:
        db, file_path, line, node = _resolve_location(
            location, Path(root).resolve() if root else None
        )
        result = query_why(
            db, file_path, line, node=node, include_events=include_events,
            include_dependency=include_dependency,
        )
    except (LocationError, sqlite3.Error) as exc:
        if as_json:
            payload: dict = {"error": str(exc)}
            if isinstance(exc, AmbiguousSymbol):
                payload["candidates"] = exc.candidates
            typer.echo(jsonlib.dumps(payload))
        else:
            console.print(Text(f"Invalid argument: {exc}"))
        raise typer.Exit(code=2) from exc

    evidence = _describe_evidence(result) if explain else []
    if as_json:
        payload = result.payload(file_path, line)
        if not result.indexed:
            payload["error"] = t("empty.no_index")
        if explain:
            payload["evidence"] = evidence
            payload["root"] = str(db.parent.parent)
        typer.echo(jsonlib.dumps(payload, ensure_ascii=False, indent=2))
    elif result.stale:
        console.print(Text(t("empty.stale_index"), style="bold yellow"))
    elif not result.indexed:
        console.print(f"[bold yellow]{t('empty.no_index')}[/]")
        console.print(f"[dim]  codegraph index . --depth 50   # {t('empty.no_index_hint')}[/]")
    else:
        if result.node is not None:
            render_code_node_header(result.node)
        if result.decisions:
            render_decision_card(file_path, line, result.decisions)
        else:
            render_not_found(file_path, line, hidden_records=result.hidden, related=result.related)
            if result.related:
                console.print(f"[dim]Context scope: {result.binding}[/]")
        for item in evidence:
            console.print(Text(f"{item['kind']} · {item['source_ref']} · {item['source_path']}"))
    if not result.decisions:
        raise typer.Exit(code=1)


def decisions_command(
    file: str = typer.Option(
        "",
        "--file",
        help="File path (omit to list decisions for every file)",
        metavar="PATH",
    ),
    timeline: bool = typer.Option(False, "--timeline", help="Show oldest-first evolution"),
    include_dependency: bool = typer.Option(
        False,
        "--include-dependency",
        help="Include dependency-bump decisions (hidden by default)",
    ),
    include_events: bool = typer.Option(
        False,
        "--include-events",
        help="Include event records (plain history: commit subjects, changelog lines)",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit machine-readable JSON instead of a table",
    ),
) -> None:
    """List the decision evolution timeline, for one file or for everything.

    Args:
        file: Target file path; omitted means every file.
        timeline: Emit oldest-first when true.
        include_dependency: Show dependency-bump decisions too.
        include_events: Show event-tier records too.
        as_json: Emit JSON for editors and scripts.
    """
    db = _resolve_db(file_path=file)
    rows = []
    if db.is_file():
        with closing(connect(db)) as conn:
            scope = normalize_user_path(file, db.parent.parent) if file else ""
            rows = scoped_decisions(conn, scope)
    filtered = select_decisions(
        rows,
        include_events=include_events,
        include_dependency=include_dependency,
    )
    if not filtered and not as_json:
        render_not_found(
            file or "this repository", hidden_records=max(len(rows) - len(filtered), 0)
        )
        raise typer.Exit(code=1)
    rows = filtered

    if as_json:
        import json as jsonlib

        ordered_json = list(rows) if timeline else list(reversed(rows))
        typer.echo(
            jsonlib.dumps(
                {
                    "file": file or None,
                    "count": len(ordered_json),
                    "decisions": [decision_to_dict(d) for d in ordered_json],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        if not ordered_json:
            raise typer.Exit(code=1)
        return

    table = Table(title=f"Decision evolution · {file or 'all files'}")
    table.add_column("Date", style="cyan")
    table.add_column("Status")
    table.add_column("Decision", overflow="fold")
    table.add_column("Kind", style="dim")
    table.add_column("Source", style="dim")
    ordered = list(rows) if timeline else list(reversed(rows))
    for decision in ordered[:15]:
        table.add_row(
            decision.timestamp.date().isoformat(),
            decision.status.value,
            decision.content,
            decision.tier.value,
            decision.source_ref,
        )
    console.print(table)


app = typer.Typer(help="Decision provenance for a source line")

if __name__ == "__main__":
    app()
