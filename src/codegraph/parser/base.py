"""Abstract parser base: shared AST extraction interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from importlib.util import resolve_name
from pathlib import Path

from codegraph.models import CodeNode, Edge

CallSite = tuple[str, str, int, str]


class BaseParser(ABC):
    """Base class for language parsers."""

    language: str = "unknown"

    def __init__(self) -> None:
        # Call sites: (caller_name, callee_name, line, file_path)
        self._calls: list[CallSite] = []

    @abstractmethod
    def parse_file(self, path: Path) -> list[CodeNode]:
        """Parse a source file and return CodeNode records.

        Args:
            path: Source file path.

        Returns:
            Extracted code nodes; empty list when parsing fails.
        """

    def parse_text(
        self,
        rel_path: str,
        source: str,
        commit_sha: str = "",
        valid_from: datetime | None = None,
    ) -> list[CodeNode]:
        """Parse source text (default: subclasses override).

        Args:
            rel_path: Repository-relative path.
            source: File contents.
            commit_sha: Optional commit stamp.
            valid_from: Optional validity start.

        Returns:
            Extracted code nodes.
        """
        raise NotImplementedError

    def extract_edges(
        self,
        nodes: list[CodeNode],
        calls: list[CallSite] | None = None,
        scope: list[CodeNode] | None = None,
    ) -> list[Edge]:
        """Derive relationship edges from hierarchy and call records.

        Args:
            nodes: Nodes parsed for the file(s) being ingested.
            calls: Call sites to resolve; defaults to the ones recorded by the
                last `parse_text` on this parser.
            scope: Extra nodes a callee may resolve to — the live graph at this
                commit — so a call into another file still produces an edge.
                Callers are always looked up among `nodes`.

        Returns:
            contains / defined_by / uses edges.
        """
        edges: list[Edge] = []
        edges.extend(self._hierarchy_edges(nodes))
        edges.extend(self._call_edges(nodes, calls, scope))
        return edges

    def _hierarchy_edges(self, nodes: list[CodeNode]) -> list[Edge]:
        """Build contains / defined_by edges from parent_uid links."""
        by_uid = {n.uid: n for n in nodes}
        edges: list[Edge] = []
        for node in nodes:
            if node.parent_uid and node.parent_uid in by_uid:
                parent = by_uid[node.parent_uid]
                edges.append(
                    Edge(
                        from_uid=parent.uid,
                        to_uid=node.uid,
                        kind="contains",
                        file_path=node.file_path,
                        line=node.line_start,
                    )
                )
                edges.append(
                    Edge(
                        from_uid=node.uid,
                        to_uid=parent.uid,
                        kind="defined_by",
                        file_path=node.file_path,
                        line=node.line_start,
                    )
                )
        return edges

    def _call_edges(
        self,
        nodes: list[CodeNode],
        calls: list[CallSite] | None = None,
        scope: list[CodeNode] | None = None,
    ) -> list[Edge]:
        """Match call sites to known nodes and emit uses edges.

        Explicit Python imports resolve against indexed modules. Other callees
        use name matching and carry a heuristic label in the graph.
        """
        sites = self._calls if calls is None else calls
        by_name: dict[str, list[CodeNode]] = {}
        callers: dict[tuple[str, str], list[CodeNode]] = {}
        for node in nodes:
            callers.setdefault((node.file_path, node.name), []).append(node)
        for node in {n.uid: n for n in [*nodes, *(scope or [])]}.values():
            by_name.setdefault(node.name, []).append(node)
        edges: dict[tuple[str, str], Edge] = {}

        for caller_name, callee_name, line, file_path in sites:
            caller = self._find_caller(
                callers.get((file_path, caller_name), []), caller_name, line, file_path
            )
            if caller is None:
                continue
            module, dot, symbol = callee_name.rpartition(".")
            resolution = "heuristic"
            if dot and caller.language == "python":
                if callee_name.startswith(".") and not module.strip("."):
                    module += "."
                targets = self._import_targets(by_name.get(symbol, []), file_path, module)
                resolution = "import"
            else:
                candidates = by_name.get(callee_name, [])
                targets = [n for n in candidates if n.file_path == file_path] or candidates
            for target in targets:
                key = (caller.uid, target.uid)
                existing = edges.get(key)
                if existing is not None and (
                    existing.resolution == "import" or resolution == "heuristic"
                ):
                    continue
                edges[key] = Edge(
                    from_uid=caller.uid, to_uid=target.uid, kind="uses",
                    file_path=file_path, line=line, resolution=resolution,
                )
        return list(edges.values())

    @staticmethod
    def _import_targets(
        candidates: list[CodeNode], caller_file: str, module: str
    ) -> list[CodeNode]:
        """Match a Python import to a unique module in the indexed source tree."""
        relative = module.startswith(".")
        if relative:
            parent = ".".join(Path(caller_file).parts[:-1])
            try:
                module = resolve_name(module, parent)
            except ImportError:
                return []
        stem = module.replace(".", "/")
        module_files = (stem + ".py", stem + "/__init__.py")
        matches = [
            n for n in candidates if n.language == "python" and n.parent_uid is None
            and (
                n.file_path in module_files
                or (not relative and any(n.file_path.endswith("/" + p) for p in module_files))
            )
        ]
        return matches if len({n.file_path for n in matches}) == 1 else []

    @staticmethod
    def _find_caller(
        nodes: list[CodeNode], caller_name: str, line: int, file_path: str
    ) -> CodeNode | None:
        """Find the innermost same-name caller that contains the call line."""
        candidates = [
            n
            for n in nodes
            if n.name == caller_name and n.file_path == file_path and n.contains_line(line)
        ]
        if not candidates:
            return None
        # Prefer the tightest range (innermost function/method)
        return min(candidates, key=lambda n: n.line_end - n.line_start)
