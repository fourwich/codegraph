"""End-to-end regressions for index history, provenance and atomic writes."""

import json
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from git import Actor, Repo
from typer.testing import CliRunner

from codegraph.cli import app
from codegraph.commands import index
from codegraph.commands.graph import load_snapshot_sqlite
from codegraph.storage import connect, db_path_for_root, list_edges_at, load_nodes

runner = CliRunner()
actor = Actor("CodeGraph", "codegraph@example.com")
same_second = "2025-01-01 12:00:00 +0000"


def _commit(repo: Repo, message: str) -> str:
    repo.git.add("-A", "--", ".", ":!.codegraph")
    return repo.index.commit(
        message, author=actor, committer=actor, author_date=same_second, commit_date=same_second
    ).hexsha


def _index(root: Path, *options: str) -> dict:
    result = runner.invoke(app, ["index", str(root), "--json", *options])
    assert result.exit_code == 0, (result.output, result.exception)
    return json.loads(result.stdout)


def _why(root: Path, location: str, *options: str):
    result = runner.invoke(app, ["why", location, "--root", str(root), "--json", *options])
    assert result.exit_code in {0, 1, 2}, (result.output, result.exception)
    return result.exit_code, json.loads(result.stdout)


def test_different_symbol_at_same_line_does_not_inherit_decision(tmp_path):
    repo = Repo.init(tmp_path)
    path = tmp_path / "app.py"
    path.write_text("def send():\n    return 1\n", encoding="utf-8")
    original = _commit(repo, "feat: send messages in batches because requests are slow")
    _index(tmp_path)
    assert _why(tmp_path, "send")[0] == 0

    path.write_text("def delete():\n    return 1\n", encoding="utf-8")
    _commit(repo, "refactor: change operation")
    _index(tmp_path)
    code, answer = _why(tmp_path, "delete", "--explain")
    assert code == 1 and answer["decisions"] == []
    assert answer["node"]["name"] == "delete"
    assert any(original in d["source_ref"] for d in answer["related"])
    assert all(item["kind"] == "file_context" for item in answer["evidence"])


def test_move_keeps_lineage_and_ambiguity_lists_scoped_methods(tmp_path):
    repo = Repo.init(tmp_path)
    path = tmp_path / "app.py"
    source = (
        "class First:\n    def save(self): return 1\n"
        "class Second:\n    def save(self): return 2\n"
    )
    path.write_text(source, encoding="utf-8")
    original = _commit(repo, "feat: save records synchronously because reads must see all writes")
    _index(tmp_path)

    path.write_text("\n" + source, encoding="utf-8")
    _commit(repo, "refactor: move classes")
    _index(tmp_path)
    status, ambiguous = _why(tmp_path, "save")
    assert status == 2
    assert ambiguous["candidates"] == ["app.py:3", "app.py:5"]
    for line in (3, 5):
        status, found = _why(tmp_path, f"app.py:{line}")
        assert status == 0 and found["node"]["name"] == "save"
        assert any(original in d["source_ref"] for d in found["decisions"])


def test_recent_window_seeds_untouched_files_and_updates_call_edges(tmp_path):
    repo = Repo.init(tmp_path)
    (tmp_path / "caller.py").write_text("def caller(): return helper()\n", encoding="utf-8")
    helper = tmp_path / "helper.py"
    helper.write_text("def helper(): return 1\n", encoding="utf-8")
    _commit(repo, "feat: add helper")
    (tmp_path / "notes.txt").write_text("keep sources untouched", encoding="utf-8")
    _commit(repo, "docs: add notes")
    initial = _index(tmp_path, "--depth", "1")
    assert (initial["nodes"], initial["edges"]) == (2, 1)

    helper.write_text("def helper(): return 2\n", encoding="utf-8")
    _commit(repo, "fix: update helper because the new policy changed")
    _index(tmp_path, "--depth", "1")
    conn = connect(db_path_for_root(tmp_path))
    try:
        rows = list_edges_at(conn, datetime.now(timezone.utc))
        assert len(rows) == 1
        assert rows[0]["from_uid"].startswith("caller.py::")
        assert rows[0]["to_uid"].startswith("helper.py::")
        history = load_nodes(conn)
        assert len(history) == 3
        current_target = next(n for n in history if n.uid == rows[0]["to_uid"])
        assert len(list_edges_at(conn, current_target.valid_from)) == 1
        assert any(n.valid_to == current_target.valid_from for n in history)
    finally:
        conn.close()
    assert _index(tmp_path, "--depth", "1")["commits"] == 0


def test_non_git_reindex_reads_the_current_source(tmp_path):
    file = tmp_path / "app.py"
    file.write_text("def before(): pass\n", encoding="utf-8")
    _index(tmp_path)
    file.write_text("def after(): pass\n", encoding="utf-8")
    _index(tmp_path)
    assert _why(tmp_path, "app.py:1")[1]["node"]["name"] == "after"


def test_failed_index_write_keeps_graph_and_checkpoint(tmp_path, monkeypatch):
    repo = Repo.init(tmp_path)
    path = tmp_path / "app.py"
    path.write_text("def before(): pass\n", encoding="utf-8")
    head = _commit(repo, "feat: add before")
    _index(tmp_path)
    path.write_text("def after(): pass\n", encoding="utf-8")
    _commit(repo, "feat: add after")

    def interrupt(*args, **kwargs):
        raise sqlite3.OperationalError("simulated failure after writing nodes")

    with monkeypatch.context() as patch:
        patch.setattr(index, "insert_edges", interrupt)
        result = runner.invoke(app, ["index", str(tmp_path), "--full"])
        assert result.exit_code == 4
    conn = connect(db_path_for_root(tmp_path))
    try:
        assert index.get_index_state(conn)["head"] == head
        assert [n.name for n in load_nodes(conn)] == ["before"]
    finally:
        conn.close()
    assert _index(tmp_path)["commits"] == 1


def test_changelog_bullets_link_only_their_own_symbol(tmp_path):
    (tmp_path / "app.py").write_text(
        "def store_data(): pass\ndef read_data(): pass\n", encoding="utf-8"
    )
    (tmp_path / "CHANGELOG.md").write_text(
        "## 1.0 (2025-01-01)\n\n### Changed\n\n"
        "- Use `store_data` because batching is faster.\n"
        "- Replace `read_data` because unicode data must be preserved.\n",
        encoding="utf-8",
    )
    _index(tmp_path)
    for symbol in ("store_data", "read_data"):
        status, answer = _why(tmp_path, symbol)
        assert status == 0
        assert len(answer["decisions"]) == 1
        assert symbol in answer["decisions"][0]["content"]
        assert answer["decisions"][0]["timestamp"].startswith("2025-01-01")


def test_adjacent_scopes_and_adr_links_agree_in_cli_web_and_export(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from codegraph.web.app import create_app

    monkeypatch.chdir(tmp_path)
    for folder in ("src", "src2"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "app.py").write_text("def app(): pass\n", encoding="utf-8")
    adr = tmp_path / "docs" / "adr"
    adr.mkdir(parents=True)
    (adr / "001.md").write_text(
        "# ADR\n\n<!-- governs: src/app.py -->\n\n"
        "## Context\nWe need to work offline.\n\n## Decision\nUse SQLite.\n",
        encoding="utf-8",
    )
    _index(tmp_path)
    day = datetime.now().astimezone().date()
    client = TestClient(create_app())
    response = client.get("/api/graph", params={"scope": "src", "at": day.isoformat()}).json()
    assert response["stats"] == {"nodes": 1, "edges": 0, "decisions": 1}
    assert load_snapshot_sqlite(tmp_path, day, "src")[:3] == (1, 0, 1)
    assert response["links"] == [{
        "node_uid": response["nodes"][0]["uid"], "decision_uid": response["decisions"][0]["uid"],
    }]
    assert not client.get("/api/graph", params={"scope": "src2"}).json()["decisions"]
    out = tmp_path / "context.md"
    result = runner.invoke(app, ["export", "--for-ai", "--scope", "src", "--output", str(out)])
    assert result.exit_code == 0
    assert "Use SQLite" in out.read_text(encoding="utf-8")


def test_incremental_matches_full_on_the_same_revisions(tmp_path):
    repo = Repo.init(tmp_path)
    source = tmp_path / "app.py"
    source.write_text("def send(): return 1\ndef run(): return send()\n", encoding="utf-8")
    _commit(repo, "feat: add sender because it groups network requests")
    _index(tmp_path, "--depth", "20")
    source.write_text("def send(): return 2\ndef run(): return send()\n", encoding="utf-8")
    _commit(repo, "fix: update sender because batching defaults changed")
    _index(tmp_path, "--depth", "20")

    def read_graph():
        conn = connect(db_path_for_root(tmp_path))
        try:
            return {
                table: set(conn.execute(f"SELECT * FROM {table}"))
                for table in ("nodes", "edges", "decisions", "decision_code_links", "call_sites")
            }
        finally:
            conn.close()

    incremental = read_graph()
    _index(tmp_path, "--depth", "20", "--full")
    assert incremental == read_graph()


def test_rewrite_rebuilds_the_index_from_reachable_commits(tmp_path):
    repo = Repo.init(tmp_path)
    source = tmp_path / "a.py"
    source.write_text("def keep(): pass\n", encoding="utf-8")
    base = _commit(repo, "feat: add initial module")
    (tmp_path / "b.py").write_text("def removed(): pass\n", encoding="utf-8")
    _commit(repo, "feat: add module that will be rewound")
    assert _index(tmp_path)["nodes"] == 2

    repo.git.reset("--hard", base)
    assert _index(tmp_path)["nodes"] == 1
    assert _why(tmp_path, "removed")[0] == 2


def test_shallow_index_seeds_boundary_without_claiming_diff_evidence(tmp_path):
    upstream_dir = tmp_path / "upstream"
    upstream_dir.mkdir()
    repo = Repo.init(upstream_dir)
    (upstream_dir / "a.py").write_text("def early(): pass\n", encoding="utf-8")
    _commit(repo, "feat: add early code")
    (upstream_dir / "b.py").write_text("def recent(): pass\n", encoding="utf-8")
    _commit(repo, "feat: add recent code because users need it")
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "--depth", "1", "--quiet", upstream_dir.as_uri(), str(shallow)],
        check=True, capture_output=True,
    )
    stats = _index(shallow)
    assert stats["nodes"] == 2
    answer = _why(shallow, "early")[1]
    assert answer["node"]["name"] == "early"
    assert not answer["decisions"]


def test_why_refuses_saved_edits_and_preserves_historical_queries(tmp_path):
    from codegraph.commands.why import query_why

    repo = Repo.init(tmp_path)
    source = tmp_path / "app.py"
    original = "def send():\n    return 1\n"
    source.write_bytes(original.encode())
    _commit(repo, "feat: batch outgoing requests because the network is slow")
    _index(tmp_path)
    source.write_bytes(original.replace("\n", "\r\n").encode())
    assert _why(tmp_path, "app.py:1")[0] == 0

    source.write_text("def drop():\n    return 0\n", encoding="utf-8")
    status, answer = _why(tmp_path, "app.py:1", "--explain")
    assert status == 1
    assert answer["stale"] is True
    assert answer["node"] is None and answer["decisions"] == []
    assert answer["evidence"] == []
    assert _index(tmp_path)["commits"] == 0
    assert _why(tmp_path, "app.py:1")[1]["stale"] is True

    historical = query_why(
        db_path_for_root(tmp_path), "app.py", 1,
        at=datetime(2025, 1, 2, tzinfo=timezone.utc),
    )
    assert historical.decisions and historical.node and historical.node.name == "send"
    _commit(repo, "refactor: remove the sender")
    _index(tmp_path)
    status, updated = _why(tmp_path, "app.py:1")
    assert status == 1 and updated["node"]["name"] == "drop"
    assert "stale" not in updated


def test_diff_distinguishes_same_second_commits(tmp_path, monkeypatch):
    repo = Repo.init(tmp_path)
    source = tmp_path / "app.py"
    source.write_text("def run(): return 1\n", encoding="utf-8")
    before = _commit(repo, "feat: group network calls because the connection is slow")
    source.write_text("def run(): return 2\n", encoding="utf-8")
    after = _commit(repo, "fix: expand the request batch because all workers now support it")
    _index(tmp_path)
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["diff", before, after, "--format", "json"])
    assert result.exit_code == 0, result.output
    changes = json.loads(result.stdout)["changes"]
    assert [(d["kind"], d["source_ref"]) for d in changes] == [("added", f"commit {after}")]


def test_diff_reads_adr_versions_from_git(tmp_path, monkeypatch):
    repo = Repo.init(tmp_path)
    (tmp_path / "app.py").write_text("def run(): pass\n", encoding="utf-8")
    adr = tmp_path / "docs" / "adr" / "001.md"
    adr.parent.mkdir(parents=True)
    template = (
        "# ADR\n\n<!-- governs: app.py -->\n\n## Status\n{}\n\n"
        "## Context\nOffline work is required.\n\n## Decision\nUse SQLite.\n"
    )
    adr.write_text(template.format("Accepted"), encoding="utf-8")
    before = _commit(repo, "docs: record the storage decision")
    adr.write_text(template.format("Superseded"), encoding="utf-8")
    after = _commit(repo, "docs: supersede the storage decision")
    _index(tmp_path)
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["diff", before, after, "--scope", "app.py", "--format", "json"])
    assert result.exit_code == 0, result.output
    changes = json.loads(result.stdout)["changes"]
    assert len(changes) == 1
    assert changes[0]["kind"] == "superseded"
    assert changes[0]["old_status"] == "accepted"
    assert changes[0]["new_status"] == "superseded"


def test_merge_imports_branch_decisions_as_context(tmp_path):
    repo = Repo.init(tmp_path)
    (tmp_path / "README.md").write_text("# Example\n", encoding="utf-8")
    _commit(repo, "docs: add example")
    main = repo.active_branch
    _index(tmp_path)
    repo.create_head("feature").checkout()
    (tmp_path / "storage.py").write_text("def load(): return 1\n", encoding="utf-8")
    feature = _commit(repo, "feat: use SQLite for storage because clients need offline writes")
    main.checkout()
    repo.index.merge_tree(repo.heads.feature)
    repo.index.commit(
        "Merge storage feature", parent_commits=(main.commit, repo.heads.feature.commit),
        author=actor, committer=actor, author_date=same_second, commit_date=same_second,
    )
    repo.git.checkout("HEAD", "--", "storage.py")
    _index(tmp_path)

    status, answer = _why(tmp_path, "storage.py:1")
    assert status == 1 and not answer["decisions"]
    assert answer["binding"] == "file"
    assert any(d["source_ref"] == f"commit {feature}" for d in answer["related"])


def test_changing_only_an_import_updates_call_edges(tmp_path):
    repo = Repo.init(tmp_path)
    app_source = tmp_path / "app.py"
    caller = "def helper(): return 0\ndef run(): return service.helper()\n"
    app_source.write_text("import west as service\n" + caller, encoding="utf-8")
    for name in ("west.py", "east.py"):
        (tmp_path / name).write_text("def helper(): return 1\n", encoding="utf-8")
    _commit(repo, "feat: add two services")
    _index(tmp_path)
    app_source.write_text("import east as service\n" + caller, encoding="utf-8")
    _commit(repo, "fix: select the other service")
    _index(tmp_path)

    conn = connect(db_path_for_root(tmp_path))
    try:
        edges = list_edges_at(conn, datetime.now(timezone.utc))
    finally:
        conn.close()
    assert len(edges) == 1 and edges[0]["resolution"] == "import"
    assert edges[0]["to_uid"].startswith("east.py::")


def test_diff_can_read_an_unindexed_branch_tip(tmp_path, monkeypatch):
    repo = Repo.init(tmp_path)
    source = tmp_path / "app.py"
    source.write_text("def run(): return 1\n", encoding="utf-8")
    before = _commit(repo, "feat: add the app")
    _index(tmp_path)
    repo.create_head("feature").checkout()
    source.write_text("def run(): return 2\n", encoding="utf-8")
    after = _commit(repo, "fix: keep the worker alive because the queue can reconnect")
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["diff", before, after, "--format", "json"])
    assert result.exit_code == 0, result.output
    items = json.loads(result.stdout)["changes"]
    assert [(item["kind"], item["source_ref"]) for item in items] == [("added", f"commit {after}")]
