"""Python tree-sitter parser."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from tree_sitter import Language, Node, Parser

from codegraph.models import CodeNode, normalize_location_path
from codegraph.parser.base import BaseParser
from codegraph.parser.common import make_node

logger = logging.getLogger(__name__)

def _grammar_language() -> Language:
    """Import the Python grammar on first use.

    The grammar is an optional dependency, so importing it here keeps
    `import codegraph.parser` working when it is absent. A missing grammar names the
    extra that installs it instead of failing with a bare ImportError.
    """
    try:
        import tree_sitter_python as tspython
    except ImportError as exc:
        raise ImportError(
            "Python support needs an optional grammar: "
            'pip install "codegraphx[python]"'
        ) from exc
    return Language(tspython.language())

_KIND_MAP = {
    "function_definition": "function",
    "class_definition": "class",
}


class PythonParser(BaseParser):
    """Parse .py files for functions/classes and call relations."""

    language = "python"

    def parse_file(self, path: Path) -> list[CodeNode]:
        """Parse a Python source file from disk."""
        try:
            rel = normalize_location_path(str(path.resolve().relative_to(Path.cwd())))
        except ValueError:
            rel = normalize_location_path(str(path))
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning("Read failed, skip %s: %s", path, exc)
            return []
        return self.parse_text(rel, source)

    def parse_text(
        self,
        rel_path: str,
        source: str,
        commit_sha: str = "",
        valid_from: datetime | None = None,
    ) -> list[CodeNode]:
        """Parse Python source text into CodeNode records."""
        rel = normalize_location_path(rel_path)
        self._calls.clear()
        self._imports: dict[str, str] = {}
        raw = source.encode("utf-8")
        tree = Parser(_grammar_language()).parse(raw)
        self._collect_imports(tree.root_node, raw)
        out: list[CodeNode] = []
        self._walk(
            tree.root_node,
            raw,
            rel,
            out,
            parent_uid=None,
            current_fn="",
            commit_sha=commit_sha,
            valid_from=valid_from,
        )
        return out

    def _walk(
        self,
        node: Node,
        raw: bytes,
        rel: str,
        out: list[CodeNode],
        parent_uid: str | None,
        current_fn: str,
        commit_sha: str = "",
        valid_from: datetime | None = None,
    ) -> None:
        """Depth-first walk collecting declarations and calls."""
        kind = _KIND_MAP.get(node.type)
        name = self._decl_name(node, raw)
        next_parent = parent_uid
        next_fn = current_fn

        if kind and name:
            code_node = make_node(
                node, rel, kind, name, parent_uid, self.language, commit_sha, valid_from
            )
            out.append(code_node)
            if kind in {"class", "function"}:
                next_parent = code_node.uid
            if kind == "function":
                next_fn = name

        if node.type == "call":
            self._record_call(node, raw, rel, current_fn if current_fn else name or "")

        for child in node.children:
            self._walk(
                child,
                raw,
                rel,
                out,
                next_parent,
                next_fn,
                commit_sha=commit_sha,
                valid_from=valid_from,
            )

    @staticmethod
    def _decl_name(node: Node, raw: bytes) -> str | None:
        """Extract function or class name."""
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return None
        return raw[name_node.start_byte : name_node.end_byte].decode("utf-8", errors="replace")

    def _collect_imports(self, root: Node, raw: bytes) -> None:
        """Collect explicit top-level Python import bindings."""
        for statement in root.named_children:
            if statement.type not in {"import_statement", "import_from_statement"}:
                continue
            module = statement.child_by_field_name("module_name")
            prefix = self._text(module, raw) if module is not None else ""
            for imported in statement.children_by_field_name("name"):
                alias = imported.child_by_field_name("alias")
                name = imported.child_by_field_name("name") or imported
                value = self._text(name, raw)
                if prefix:
                    separator = "" if prefix.endswith(".") else "."
                    target = f"{prefix}{separator}{value}"
                else:
                    target = value if alias is not None else value.split(".", 1)[0]
                local = self._text(alias, raw) if alias is not None else value.split(".", 1)[0]
                self._imports[local] = target

    @staticmethod
    def _text(node: Node, raw: bytes) -> str:
        return raw[node.start_byte : node.end_byte].decode("utf-8", errors="replace")

    def _record_call(self, node: Node, raw: bytes, rel: str, caller_name: str) -> None:
        """Record a call site with its callee name."""
        fn = node.child_by_field_name("function")
        if fn is None:
            return
        name = self._dotted_name(fn, raw)
        root, _, suffix = name.partition(".")
        imported = self._imports.get(root)
        if imported:
            callee = f"{imported}.{suffix}" if suffix else imported
        else:
            attr = fn.child_by_field_name("attribute")
            callee = self._text(attr, raw) if attr is not None else name
        if not callee:
            return
        line = node.start_point[0] + 1
        self._calls.append((caller_name, callee, line, rel))

    @classmethod
    def _dotted_name(cls, node: Node, raw: bytes) -> str:
        if node.type == "identifier":
            return cls._text(node, raw)
        if node.type == "attribute":
            receiver = node.child_by_field_name("object")
            attr = node.child_by_field_name("attribute")
            if receiver is not None and attr is not None:
                prefix = cls._dotted_name(receiver, raw)
                if prefix:
                    return f"{prefix}.{cls._text(attr, raw)}"
        return ""
