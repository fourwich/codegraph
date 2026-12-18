"""Git history access via GitPython."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CommitInfo:
    """Lightweight commit metadata."""

    sha: str
    author: str
    timestamp: datetime
    message: str
    changed_files: list[str] = field(default_factory=list)
    parents: tuple[str, ...] = ()


class GitHistory:
    """Read commits and file snapshots from a local Git repository."""

    def __init__(self, repo_path: Path) -> None:
        """Open the repository at repo_path.

        Args:
            repo_path: Working tree or .git parent directory.

        Raises:
            ValueError: When the path is not a Git repository.
        """
        from git import InvalidGitRepositoryError, Repo

        self._path = repo_path.expanduser().resolve()
        try:
            # Prefer the directory itself; fall back to parents only if it is inside a worktree.
            self._repo = Repo(str(self._path))
        except InvalidGitRepositoryError:
            try:
                self._repo = Repo(str(self._path), search_parent_directories=True)
                root = Path(self._repo.working_dir).resolve()
                if self._path != root and root not in self._path.parents:
                    raise ValueError(f"Not a git repository: {repo_path}")
            except InvalidGitRepositoryError as exc:
                raise ValueError(f"Not a git repository: {repo_path}") from exc

        shallow = Path(self._repo.common_dir) / "shallow"
        self._shallow = (
            set(shallow.read_text(encoding="ascii").splitlines()) if shallow.is_file() else set()
        )

    @property
    def root(self) -> Path:
        """Return the repository working tree root."""
        return Path(self._repo.working_dir)

    def iter_commits(
        self, since: str | None = None, depth: int | None = None
    ) -> Iterator[CommitInfo]:
        """Yield commits from newest to oldest.

        Args:
            since: Optional ISO date lower bound (inclusive).
            depth: Optional max number of commits to yield.

        Yields:
            CommitInfo records.
        """
        kwargs: dict = {"max_count": depth} if depth else {}
        try:
            commits = list(self._repo.iter_commits("HEAD", **kwargs))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to list commits: %s", exc)
            return

        for commit in commits:
            try:
                info = self._to_info(commit)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Skip commit %s: %s", getattr(commit, "hexsha", "?"), exc)
                continue
            if since and info.timestamp.date().isoformat() < since:
                continue
            yield info

    def first_parent_commits(
        self, head: str, *, depth: int | None = None, after: str | None = None
    ) -> list[CommitInfo]:
        """Return one linear history, newest first, without expanding old diffs."""
        rev = f"{after}..{head}" if after else head
        commits = (
            self._repo.iter_commits(rev, first_parent=True, max_count=depth)
            if depth else self._repo.iter_commits(rev, first_parent=True)
        )
        return [self._to_info(c) for c in commits]

    def decision_commits(self, snapshots: list[CommitInfo]) -> list[CommitInfo]:
        """Include the commits merged into the indexed first-parent window."""
        if not any(len(commit.parents) > 1 for commit in snapshots):
            return list(reversed(snapshots))
        first, last = snapshots[0], snapshots[-1]
        rev = f"{first.parents[0]}..{last.sha}" if first.parents else last.sha
        known = {commit.sha: commit for commit in snapshots}
        return [
            known.get(commit.hexsha) or self._to_info(commit)
            for commit in self._repo.iter_commits(rev)
        ]

    def reachable_commits(self, sha: str) -> set[str]:
        """Return the ancestry Git can resolve in this checkout, including sha."""
        return set(self._repo.git.rev_list(sha).splitlines())

    def commit_info(self, sha: str) -> CommitInfo:
        """Read metadata and changed files for a selected commit."""
        return self._to_info(self._repo.commit(sha))

    def document_paths(self, sha: str) -> tuple[list[str], list[str]]:
        """List root documents and direct children of docs/adr at a Git ref."""
        tree = self._repo.commit(sha).tree
        root_files = [str(blob.path) for blob in tree.blobs]
        try:
            adr = tree / "docs/adr"
        except KeyError:
            return root_files, []
        if adr.type != "tree":
            return root_files, []
        return root_files, sorted(
            str(blob.path) for blob in adr.blobs if str(blob.path).endswith(".md")
        )

    def last_change_at(self, sha: str, path: str) -> datetime | None:
        stamp = self._repo.git.log("-1", "--format=%ct", sha, "--", path)
        return datetime.fromtimestamp(int(stamp), tz=timezone.utc) if stamp else None

    def first_parent_contains(self, head: str, ancestor: str) -> bool:
        """Check ancestry along the snapshots represented by the index."""
        return ancestor in self._repo.git.rev_list("--first-parent", head).splitlines()

    def head_sha(self) -> str:
        """Read HEAD once for a consistent indexing snapshot."""
        if not self._repo.head.is_valid():
            return ""
        return self._repo.head.commit.hexsha

    def get_file_at_commit(self, commit_sha: str, file_path: str) -> str:
        """Return file text at a commit.

        Args:
            commit_sha: Commit hexsha.
            file_path: Path relative to the repo root.

        Returns:
            File contents as text. Empty string when missing.
        """
        rel = file_path.replace("\\", "/")
        tree = self._repo.commit(commit_sha).tree
        try:
            blob = tree / rel
        except KeyError:
            return ""
        if blob.type != "blob" or blob.mode == 0o120000:
            return ""
        return blob.data_stream.read().decode("utf-8", errors="replace")

    def get_commits_touching(self, file_path: str) -> list[CommitInfo]:
        """Return commits that modified a path (newest first)."""
        rel = file_path.replace("\\", "/")
        try:
            commits = list(self._repo.iter_commits("HEAD", paths=rel))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to list commits for %s: %s", rel, exc)
            return []
        out: list[CommitInfo] = []
        for commit in commits:
            try:
                out.append(self._to_info(commit))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Skip commit for %s: %s", rel, exc)
        return out

    def list_files_at_commit(self, commit_sha: str) -> list[str]:
        """List blob paths under the tree at a commit."""
        tree = self._repo.commit(commit_sha).tree
        paths: list[str] = []
        for blob in tree.traverse():
            if getattr(blob, "type", None) == "blob":
                paths.append(str(getattr(blob, "path", "")))
        return paths

    def _to_info(self, commit) -> CommitInfo:
        """Convert a GitPython commit into CommitInfo."""
        timestamp = datetime.fromtimestamp(commit.committed_date, tz=timezone.utc)
        changed: list[str] = []
        parents = commit.parents if commit.hexsha not in self._shallow else ()
        try:
            if parents:
                diffs = parents[0].diff(commit, create_patch=False)
                for diff in diffs:
                    for path in (diff.a_path, diff.b_path):
                        if path and path not in changed:
                            changed.append(path)
            else:
                changed = [item.path for item in commit.tree.traverse() if item.type == "blob"]
        except Exception:
            logger.exception("Cannot read changed files for %s", commit.hexsha)
            raise

        return CommitInfo(
            sha=commit.hexsha,
            author=str(commit.author),
            timestamp=timestamp,
            message=commit.message or "",
            changed_files=changed,
            parents=tuple(parent.hexsha for parent in parents),
        )
