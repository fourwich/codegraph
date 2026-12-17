"""Measure cold, unchanged and one-file Git indexing with a fixed source fixture."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory


def _git(root: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "CodeGraph benchmark",
        "GIT_AUTHOR_EMAIL": "bench@example.invalid",
        "GIT_COMMITTER_NAME": "CodeGraph benchmark",
        "GIT_COMMITTER_EMAIL": "bench@example.invalid",
        "GIT_AUTHOR_DATE": "2025-01-01T12:00:00Z",
        "GIT_COMMITTER_DATE": "2025-01-01T12:00:00Z",
    }
    return subprocess.check_output(
        ["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
        cwd=root, env=env, text=True, encoding="utf-8",
    ).strip()


def generate_repo(root: Path, file_count: int) -> None:
    for i in range(file_count):
        (root / f"mod_{i:05d}.py").write_text(
            f"def helper_{i}():\n    return {i}\n\n"
            f"def main_{i}():\n    return helper_{i}()\n",
            encoding="utf-8", newline="\n",
        )
    (root / ".gitattributes").write_text("* text eol=lf\n", encoding="utf-8", newline="\n")
    (root / ".gitignore").write_text(".codegraph/\n", encoding="utf-8", newline="\n")
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "feat: add benchmark functions")


def _sample(root: Path) -> dict:
    start = time.perf_counter()
    result = subprocess.run(
        [sys.executable, "-m", "codegraph.cli", "index", str(root), "--depth", "20", "--json"],
        check=True, capture_output=True, encoding="utf-8",
    )
    stats = json.loads(result.stdout)
    del stats["root"]
    return {"seconds": round(time.perf_counter() - start, 3), **stats}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", default=1000, type=int)
    args = parser.parse_args()
    if args.files < 1:
        parser.error("--files must be positive")
    with TemporaryDirectory(prefix="codegraph-bench-") as directory:
        root = Path(directory)
        generate_repo(root, args.files)
        base = _git(root, "rev-parse", "HEAD")
        cold = _sample(root)
        unchanged = _sample(root)
        first = root / "mod_00000.py"
        first.write_text(
            first.read_text(encoding="utf-8").replace("return 0", "return 42"),
            encoding="utf-8", newline="\n",
        )
        _git(root, "add", "mod_00000.py")
        _git(root, "commit", "-qm", "fix: change one result because the benchmark needs an edit")
        updated = _sample(root)
        report = {
            "files": args.files, "base": base, "changed": _git(root, "rev-parse", "HEAD"),
            "cold": cold, "unchanged": unchanged, "one_file_changed": updated,
        }
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
