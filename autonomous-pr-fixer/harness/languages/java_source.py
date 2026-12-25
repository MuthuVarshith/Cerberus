"""Java source files, read with Tree-sitter: nothing from the repository is executed."""
from __future__ import annotations

import os
import posixpath
import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from harness.languages.source import Definition, Import, Source, node_text, read_text, tree_sitter_parser

_TYPES = {"class_declaration": "class", "record_declaration": "class", "enum_declaration": "class",
          "interface_declaration": "type", "annotation_type_declaration": "type"}
_METHODS = {"method_declaration", "constructor_declaration", "compact_constructor_declaration", "annotation_type_element_declaration"}
_TEST_ANNOTATIONS = {"Test", "ParameterizedTest", "RepeatedTest", "TestFactory", "TestTemplate", "Theory", "Property", "RetryingTest", "CartesianTest"}

_TEST_SET = re.compile(r"(^|/)src/(test|[A-Za-z]+Test|test[A-Z][A-Za-z]*|it|tests)/")
_TEST_DIRS = frozenset({"test", "tests", "testing"})
_TEST_NAME = re.compile(r"(?:^|[a-z0-9])(?:Test|Tests|TestCase|IT)\.java$|^Test[A-Z]\w*\.java$")
_TEST_SETUP = re.compile(r"(^|/)(junit-platform\.properties|testng(-\w+)?\.xml|META-INF/services/org\.(junit|testng)\.[\w.]+)$")
# Build output: a directory of that name before the source directory. Below it, the name is a package.
_OUTPUT = re.compile(r"^(?:(?!src/)[^/]+/)*(?:target|build|out|bin)/")


def is_test_setup(path: str) -> bool:
    return bool(_TEST_SETUP.search(path)) and "/main/" not in path


def is_test_path(path: str) -> bool:
    if not path.endswith(".java"):
        return is_test_setup(path)
    if re.search(r"(^|/)src/main/", path):
        return False
    parts = path.split("/")
    return bool(_TEST_SET.search(path)) or any(p in _TEST_DIRS for p in parts[:-1]) or bool(_TEST_NAME.search(parts[-1]))


def is_generated(path: str) -> bool:
    return bool(_OUTPUT.match(path)) or path.endswith(("/package-info.java", "/module-info.java"))


def _annotations(node: Any) -> Set[str]:
    modifiers = next((c for c in node.children if c.type == "modifiers"), None)
    return {node_text(a.child_by_field_name("name")).rsplit(".", 1)[-1]
            for a in (modifiers.children if modifiers is not None else ()) if a.type in ("marker_annotation", "annotation")}


def _is_test_method(node: Any, name: str) -> bool:
    if _annotations(node) & _TEST_ANNOTATIONS:
        return True
    parameters = node.child_by_field_name("parameters")  # JUnit 3
    return (name.startswith("test") and node_text(node.child_by_field_name("type")) == "void"
            and parameters is not None and not parameters.named_children)


def package_of(text: str) -> str:
    found = re.search(r"(?m)^\s*package\s+([\w.]+)\s*;", text)
    return found.group(1) if found else ""


def read_source(path: str, text: str) -> Source:
    """Types used without an import are listed as imports from the file's own package; `resolve` finds the real ones."""
    tree = tree_sitter_parser("tree_sitter_java").parse(text.encode("utf-8", "replace"))
    out = Source(clean=not tree.root_node.has_error)
    package = package_of(text)
    used: Dict[str, int] = {}
    todo: List[Tuple[Any, Optional[str]]] = [(tree.root_node, None)]
    while todo:
        node, scope = todo.pop()
        kind, line, inner = node.type, node.start_point[0] + 1, scope
        if kind == "import_declaration":
            name = re.sub(r"^import\s+(static\s+)?|\s*;$|\s", "", node_text(node))
            out.imports.append(Import(name, line, [] if name.endswith("*") else [name.rsplit(".", 1)[-1]]))
            continue
        if kind == "package_declaration":
            continue
        if kind in _TYPES or kind in _METHODS:
            name = node_text(node.child_by_field_name("name"))
            if name:
                parameters = node.child_by_field_name("parameters")
                definition = Definition(name, _TYPES.get(kind, "method"), line, node.end_point[0] + 1, scope,
                                        [node_text(p)[:60] for p in parameters.named_children if "comment" not in p.type] if parameters is not None else [])
                out.definitions.append(definition)
                inner = definition.qualified_name
                if kind == "method_declaration" and _is_test_method(node, name):
                    out.test_names.append(name)
        elif kind == "field_declaration":
            for declarator in node.children_by_field_name("declarator"):
                out.definitions.append(Definition(node_text(declarator.child_by_field_name("name")), "value", line, node.end_point[0] + 1, scope))
        elif kind == "method_invocation":
            target = node.child_by_field_name("object")
            out.called.add(node_text(target if target is not None and target.type == "identifier" else node.child_by_field_name("name")))
            if target is not None and target.type == "identifier" and node_text(target)[:1].isupper():
                used.setdefault(node_text(target), line)
        elif kind == "object_creation_expression":
            out.called.add(node_text(node.child_by_field_name("type")).split("<")[0])
        elif kind in ("field_access", "method_reference") and node.named_children and node.named_children[0].type == "identifier":
            if node_text(node.named_children[0])[:1].isupper():
                used.setdefault(node_text(node.named_children[0]), line)
        if kind in ("identifier", "type_identifier"):
            out.identifiers.add(node_text(node))
            if kind == "type_identifier":
                used.setdefault(node_text(node), line)
        todo.extend((c, inner) for c in reversed(node.children))
    known = {n for i in out.imports for n in i.names} | {d.name for d in out.definitions if d.kind in ("class", "type")}
    out.imports += [Import(f"{package}.{name}" if package else name, line, [name]) for name, line in used.items() if name not in known]
    out.definitions.sort(key=lambda d: (d.start, -d.end))
    return out


def main_type(source: Source, text: str) -> str:
    """The type a test file has to be named after: its public one, else the one with the tests, else the first."""
    top = [d for d in source.definitions if d.parent is None and d.kind in ("class", "type")]
    public = re.search(r"(?m)^\s*public\s+(?:(?:final|abstract|strictfp|sealed|non-sealed)\s+)*(?:class|interface|enum|record)\s+(\w+)", text)
    if public and any(d.name == public.group(1) for d in top):
        return public.group(1)
    tests = set(source.test_names)
    holding = [d.name for d in top if any(m.name in tests and m.parent and m.parent.split(".")[0] == d.name for m in source.definitions)]
    return (holding or [d.name for d in top] or [""])[0]


class SourceRoots:
    """The directories packages start in, found from the package lines of the base commit's files. Files are looked up live."""

    def __init__(self, workspace_dir: str, files: Iterable[str]):
        self.workspace_dir = workspace_dir
        self.files: Dict[str, int] = {}
        roots: Dict[str, str] = {}
        for path in files:
            directory = posixpath.dirname(path)
            if directory not in roots:
                inside = package_of(read_text(workspace_dir, path) or "").replace(".", "/")
                if not inside or directory == inside or directory.endswith(f"/{inside}"):
                    roots[directory] = directory[:len(directory) - len(inside)].rstrip("/") if inside else directory
            if directory in roots:
                self.files[roots[directory]] = self.files.get(roots[directory], 0) + 1

    def near(self, path: str) -> List[str]:
        """The roots, those of the same module as `path` first."""
        return sorted(self.files, key=lambda r: (-len(posixpath.commonprefix([r + "/", path])), r))

    def is_file(self, path: str) -> bool:
        full = os.path.join(self.workspace_dir, *path.split("/"))
        return os.path.isfile(full) and not os.path.islink(full)

    def class_file(self, name: str, near: str = "") -> Optional[str]:
        """File of a fully qualified class. Nested classes and static members are in their outer class's file."""
        parts = re.split(r"[.$]", name)
        for size in range(len(parts), 0, -1):
            for root in self.near(near):
                path = posixpath.join(root, *parts[:size]) + ".java"
                if self.is_file(path):
                    return path
        return None

    def package_files(self, package: str) -> List[str]:
        found = []
        for root in sorted(self.files):
            directory = os.path.join(self.workspace_dir, root, *package.split("."))
            if os.path.isdir(directory):
                found += [posixpath.join(root, *package.split("."), n) for n in sorted(os.listdir(directory)) if n.endswith(".java")]
        return found
