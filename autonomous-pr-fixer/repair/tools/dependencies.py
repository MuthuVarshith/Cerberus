"""find_dependencies: what a Python file imports, and which files and tests import it (AST, no execution)."""
from __future__ import annotations

import ast
import posixpath
from collections import defaultdict
from typing import Any, Dict, List, Set, Tuple, Union

from pydantic import BaseModel, Field

from harness.languages import js_source
from harness.languages.javascript import JavaScriptPack
from harness.scope_gate import is_test_path
from repair.tools.base import NOT_FOUND, Tool, ToolContext, ToolError, check_readable
from repair.tools.files import read_lines

MAX_LISTED = 40


def module_name(path: str, files: Set[str]) -> str:
    """Dotted name of a file, taken from the topmost directory that is still a package."""
    parts = path[:-3].split("/")
    root = len(parts) - 1
    while root > 0 and "/".join(parts[:root] + ["__init__.py"]) in files:
        root -= 1
    names = parts[root:]
    if names[-1] == "__init__" and len(names) > 1:
        names = names[:-1]
    return ".".join(names)


class ImportGraph:
    """Repository-internal imports. edges[a][b] = line in a of the first import of b."""

    def __init__(self, sources: Dict[str, str]):
        files = set(sources)
        self.modules: Dict[str, List[str]] = defaultdict(list)
        for path in sorted(files):
            # Registered under the package name and the full path, so namespace packages also resolve.
            full = path[:-3].replace("/", ".").removesuffix(".__init__")
            for name in {module_name(path, files), full}:
                self.modules[name].append(path)
        self.edges: Dict[str, Dict[str, int]] = {}
        self.importers: Dict[str, Dict[str, int]] = defaultdict(dict)
        for path, text in sources.items():
            self.edges[path] = self._imports(path, text, files)
            for target, line in self.edges[path].items():
                self.importers[target][path] = line

    def _resolve(self, dotted: str) -> List[str]:
        """The file(s) for a dotted name, or for its longest importable prefix."""
        while dotted:
            if dotted in self.modules:
                return self.modules[dotted]
            dotted = dotted.rpartition(".")[0]
        return []

    def _imports(self, path: str, text: str, files: Set[str]) -> Dict[str, int]:
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            return {}
        package = posixpath.dirname(path).replace("/", ".")
        found: Dict[str, int] = {}
        names: List[Tuple[str, int]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names += [(a.name, node.lineno) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = package.split(".") if package else []
                    if node.level - 1 > len(parts):
                        continue
                    parts = parts[:len(parts) - (node.level - 1)]
                    base = ".".join(parts + ([node.module] if node.module else []))
                names += [(f"{base}.{a.name}".strip("."), node.lineno) for a in node.names]
        for dotted, line in sorted(names, key=lambda n: n[1]):
            for target in self._resolve(dotted):
                if target != path:
                    found.setdefault(target, line)
        return found


class JavaScriptImportGraph:
    """The same edges for JavaScript and TypeScript files."""

    def __init__(self, sources: Dict[str, str], resolver: js_source.Resolver):
        self.edges: Dict[str, Dict[str, int]] = {}
        self.importers: Dict[str, Dict[str, int]] = defaultdict(dict)
        for path, text in sources.items():
            found = self.edges[path] = {}
            for item in js_source.read_source(path, text).imports:
                target = resolver.resolve(item.source, path)
                if target and target != path:
                    found.setdefault(target, item.line)
                    self.importers[target].setdefault(path, item.line)


def build_import_graph(ctx: ToolContext) -> Union[ImportGraph, JavaScriptImportGraph]:
    sources: Dict[str, str] = {}
    for path in ctx.index().file_indexes:
        try:
            sources[path] = "\n".join(read_lines(ctx, path))
        except ToolError:
            continue
    if isinstance(ctx.language, JavaScriptPack):
        return JavaScriptImportGraph(sources, ctx.language.resolver)
    return ImportGraph(sources)


class FindDependenciesInput(BaseModel):
    path: str = Field(description="Repository-relative Python file, e.g. 'pkg/module.py'")


class FindDependencies(Tool):
    name = "find_dependencies"
    description = ("For one Python file, list the repository files it imports, the source files that import it and the "
                   "tests that import it, with the line of each import. Use it before changing shared code to see what "
                   "a change can break. Only direct, static imports are found: dynamic imports and third-party "
                   "packages are not listed, and an import does not prove that a changed function is used.")
    Input = FindDependenciesInput

    def run(self, ctx: ToolContext, args: FindDependenciesInput) -> Dict[str, Any]:
        path = check_readable(args.path)
        graph = ctx.import_graph()
        if path not in graph.edges:
            raise ToolError(NOT_FOUND, f"{path} is not an indexed {ctx.language.label} file.")

        def rows(items: Dict[str, int]) -> List[Dict[str, Any]]:
            return [{"file": f, "line": n} for f, n in sorted(items.items())][:MAX_LISTED]

        users = graph.importers.get(path, {})
        source = {f: n for f, n in users.items() if not is_test_path(f)}
        tests = {f: n for f, n in users.items() if is_test_path(f)}
        imports = graph.edges[path]
        return {"path": path, "imports": rows(imports), "imported_by": rows(source), "tests": rows(tests),
                "totals": {"imports": len(imports), "imported_by": len(source), "tests": len(tests)}}
