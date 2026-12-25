"""
AST and Structural Indexing Engine.
Extracts functions, classes, methods, parameters, line spans, imports,
module relationships, and test-to-source links using Tree-sitter with Python AST fallback.
Files of other languages are read by their pack in harness/languages/.
Represents symbols with stable identifiers: file_path::Parent.name
"""
from __future__ import annotations

import ast
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

# Attempt tree-sitter import
try:
    from tree_sitter import Language, Parser
    import tree_sitter_python
    PY_LANGUAGE = Language(tree_sitter_python.language())
    TS_AVAILABLE = True
except Exception:
    TS_AVAILABLE = False


@dataclass
class SymbolNode:
    name: str
    kind: str  # "function", "class", "method"
    file_path: str
    line_start: int
    line_end: int
    parent: Optional[str] = None
    parameters: List[str] = field(default_factory=list)
    docstring: Optional[str] = None
    references: List[str] = field(default_factory=list)

    @property
    def qualified_name(self) -> str:
        if self.parent:
            return f"{self.parent}.{self.name}"
        return self.name

    @property
    def stable_id(self) -> str:
        """Stable identifier: src/parser.py::Parser.parse"""
        return f"{self.file_path}::{self.qualified_name}"


@dataclass
class FileIndex:
    file_path: str
    is_test: bool
    imports: List[str] = field(default_factory=list)
    symbols: List[SymbolNode] = field(default_factory=list)
    tested_modules: List[str] = field(default_factory=list)


class ASTIndexer:
    """Builds and queries structural AST indexes for a repository in one of the supported languages.

    By default only plain top-level functions, classes and their direct methods are indexed. Symbol
    matches choose the one file a patch may change (main.py, LOCALIZATION), so indexing more would
    change what the gate admits. `complete=True`, for the agent's tools, also indexes async, nested
    and conditional definitions and files with a byte order mark, and starts a symbol at its decorators.
    """

    def __init__(self, workspace_dir: str, complete: bool = False, language: str = "python"):
        self.workspace_dir = os.path.abspath(workspace_dir)
        self.complete = complete
        self.language = language
        self.file_indexes: Dict[str, FileIndex] = {}
        self.symbol_lookup: Dict[str, List[SymbolNode]] = {}
        self.test_to_source_map: Dict[str, List[str]] = {}
        self.parser = Parser(PY_LANGUAGE) if TS_AVAILABLE else None

    def index_repository(self) -> Dict[str, FileIndex]:
        self.file_indexes.clear()
        self.symbol_lookup.clear()
        self.test_to_source_map.clear()
        if self.language != "python":
            self._index_sources()
            return self.file_indexes

        for root, dirs, files in os.walk(self.workspace_dir):
            # Sorted: the gate breaks ties by this order, and a disk may list files in any.
            dirs[:] = [
                d
                for d in sorted(dirs)
                if not d.startswith(".")
                and d not in ("__pycache__", "venv", "env", "node_modules", ".git")
            ]
            for file in sorted(files):
                if not file.endswith(".py"):
                    continue
                full_path = os.path.join(root, file)
                if os.path.islink(full_path):
                    continue  # never follow a workspace symlink from the host
                rel_path = os.path.relpath(full_path, self.workspace_dir).replace("\\", "/")
                self._index_file(full_path, rel_path)

        self._link_tests_to_source()
        return self.file_indexes

    def _index_file(self, full_path: str, rel_path: str) -> None:
        is_test = (
            "test" in rel_path.lower()
            or os.path.basename(rel_path).startswith("test_")
            or os.path.basename(rel_path).endswith("_test.py")
        )

        try:
            with open(full_path, "r", encoding="utf-8-sig" if self.complete else "utf-8", errors="replace") as f:
                content = f.read()
            tree = ast.parse(content, filename=rel_path)
        except Exception:
            return

        imports: List[str] = []
        symbols: List[SymbolNode] = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports.append(node.module)

        for node, parent, kind in self._definitions(tree):
            start = node.lineno
            if self.complete:
                start = min([start, *(d.lineno for d in node.decorator_list)])
            sym = SymbolNode(
                name=node.name,
                kind=kind,
                file_path=rel_path,
                line_start=start,
                line_end=getattr(node, "end_lineno", node.lineno),
                parent=parent,
                parameters=[] if kind == "class" else [arg.arg for arg in node.args.args],
                docstring=ast.get_docstring(node),
            )
            symbols.append(sym)
            self._add_to_lookup(sym)

        self.file_indexes[rel_path] = FileIndex(
            file_path=rel_path,
            is_test=is_test,
            imports=imports,
            symbols=symbols,
        )

    def _add_to_lookup(self, sym: SymbolNode) -> None:
        self.symbol_lookup.setdefault(sym.name.lower(), []).append(sym)
        if sym.parent:
            self.symbol_lookup.setdefault(sym.qualified_name.lower(), []).append(sym)
        self.symbol_lookup.setdefault(sym.stable_id.lower(), []).append(sym)

    def _index_sources(self) -> None:
        from harness.languages import PACKS
        from harness.languages.source import read_text
        pack = PACKS[self.language](self.workspace_dir)
        for path in pack.source_files(self.workspace_dir):
            text = read_text(self.workspace_dir, path)
            if text is None:
                continue
            source = pack.read_source(path, text)
            symbols = [SymbolNode(d.name, d.kind, path, d.start, d.end, d.parent, d.parameters) for d in source.definitions
                       if self.complete or d.parent is None or d.kind == "method"]
            self.file_indexes[path] = FileIndex(path, pack.is_test_path(path), [i.source for i in source.imports], symbols)
            for sym in symbols:
                self._add_to_lookup(sym)
        for path, index in self.file_indexes.items():
            if index.is_test:
                found = [f for i in index.imports for f in pack.resolve(i, path)]
                index.tested_modules = [f for f in dict.fromkeys(found) if f in self.file_indexes and not self.file_indexes[f].is_test]
                self.test_to_source_map[path] = index.tested_modules

    def _definitions(self, tree: ast.Module) -> List[Tuple[Any, Optional[str], str]]:
        """(node, qualified parent, kind) for each definition to index, in source order."""
        found: List[Tuple[Any, Optional[str], str]] = []
        if not self.complete:
            for node in tree.body:
                if isinstance(node, ast.FunctionDef):
                    found.append((node, None, "function"))
                elif isinstance(node, ast.ClassDef):
                    found.append((node, None, "class"))
                    found += [(m, node.name, "method") for m in node.body if isinstance(m, ast.FunctionDef)]
            return found

        todo: List[Tuple[Any, Optional[str], str]] = [(tree, None, "function")]
        while todo:
            outer, parent, function_kind = todo.pop()
            for node in ast.iter_child_nodes(outer):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    is_class = isinstance(node, ast.ClassDef)
                    found.append((node, parent, "class" if is_class else function_kind))
                    todo.append((node, f"{parent}.{node.name}" if parent else node.name,
                                 "method" if is_class else "function"))
                elif not isinstance(node, ast.expr):  # if, try, with: the definitions inside keep this scope
                    todo.append((node, parent, function_kind))
        return sorted(found, key=lambda f: f[0].lineno)

    def _link_tests_to_source(self) -> None:
        for rel_path, f_index in self.file_indexes.items():
            if not f_index.is_test:
                continue

            base = os.path.basename(rel_path)
            target_candidates = []
            if base.startswith("test_"):
                target_candidates.append(base[5:])
            if base.endswith("_test.py"):
                target_candidates.append(base[:-8] + ".py")

            tested_modules = []
            for candidate in target_candidates:
                for src_path, src_index in self.file_indexes.items():
                    if not src_index.is_test and os.path.basename(src_path) == candidate:
                        tested_modules.append(src_path)

            for imp in f_index.imports:
                for src_path, src_index in self.file_indexes.items():
                    if not src_index.is_test:
                        mod_name = os.path.splitext(os.path.basename(src_path))[0]
                        if imp == mod_name or imp.endswith(f".{mod_name}"):
                            tested_modules.append(src_path)

            f_index.tested_modules = list(dict.fromkeys(tested_modules))
            self.test_to_source_map[rel_path] = f_index.tested_modules
