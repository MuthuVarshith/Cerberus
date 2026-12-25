"""C# source files, read with Tree-sitter: nothing from the repository is executed."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Dict, List, Optional, Set, Tuple

from harness.languages.source import SKIP_DIRS as COMMON_SKIP_DIRS
from harness.languages.source import Definition, Import, Source, node_text, read_text, tree_sitter_parser, walk_files

EXTENSIONS = (".cs",)
SKIP_DIRS = COMMON_SKIP_DIRS | {"bin", "obj", "artifacts", "TestResults"}

#: The word Test as a part of a name: Shop.Tests, UnitTests, ParserTest.cs; not Latest or Contest.
_TEST_DIR = re.compile(r"(^|[a-z0-9._-])(Tests?|Specs?)($|[._-])|^(tests?|specs?)$|[._-](tests?|specs?)$")
_TEST_FILE = re.compile(r"(^|[a-z0-9._-])(Tests?|Specs?)(\.[\w]+)?\.cs$|^[Tt]ests?\.cs$")
_SNAPSHOT = re.compile(r"\.(verified|approved)\.\w+$")
_TEST_SETUP = re.compile(r"(\.runsettings|\.testsettings)$|^(xunit\.runner(\.\w+)?\.json|testconfig\.json|\w[\w.]*\.testconfig\.json)$", re.IGNORECASE)
_PROJECT_FILE = re.compile(r"\.(csproj|props|targets)$", re.IGNORECASE)
_GENERATED = re.compile(r"(\.g|\.g\.i|\.designer|\.generated|\.assemblyattributes|assemblyinfo)\.cs$", re.IGNORECASE)

_TYPES = {"class_declaration": "class", "struct_declaration": "class", "record_declaration": "class", "record_struct_declaration": "class",
          "interface_declaration": "type", "enum_declaration": "type", "delegate_declaration": "type"}
_MEMBERS = {"method_declaration", "constructor_declaration", "property_declaration"}
#: Attributes of xUnit, NUnit, MSTest and TUnit that make a method a test.
TEST_ATTRIBUTES = frozenset({"Fact", "Theory", "Test", "TestCase", "TestCaseSource", "TestMethod", "DataTestMethod", "SkippableFact",
                             "SkippableTheory", "StaFact", "WpfFact", "UIFact", "Property"})


def _in_test_project(path: str) -> bool:
    return any(_TEST_DIR.search(p) for p in path.split("/")[:-1])


def is_test_setup(path: str) -> bool:
    """Runner settings, and the project files of a test project: they decide which tests exist and how they run."""
    name = path.rsplit("/", 1)[-1]
    if _TEST_SETUP.search(name):
        return True
    return bool(_PROJECT_FILE.search(name)) and (_in_test_project(path) or bool(_TEST_DIR.search(name.rsplit(".", 1)[0])))


def is_test_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    if name.endswith(EXTENSIONS):
        return _in_test_project(path) or bool(_TEST_FILE.search(name))
    return bool(_SNAPSHOT.search(name)) or is_test_setup(path)


def is_generated(path: str) -> bool:
    return bool(_GENERATED.search(path))


@dataclass
class Type:
    namespace: str
    name: str  # Outer+Inner for a nested one, as the test runners write it
    partial: bool = False
    static: bool = False

    @property
    def full_name(self) -> str:
        return f"{self.namespace}.{self.name}" if self.namespace else self.name


@dataclass
class CSharpFile:
    source: Source = field(default_factory=Source)
    types: List[Type] = field(default_factory=list)
    extensions: Set[str] = field(default_factory=set)  # extension methods, which are used without naming their class


def _parameters(node: Any) -> List[str]:
    params = node.child_by_field_name("parameters")
    return [node_text(p)[:60] for p in params.named_children if p.type == "parameter"] if params is not None else []


def _modifiers(node: Any) -> Set[str]:
    return {node_text(c) for c in node.children if c.type == "modifier"}


def _attributes(node: Any) -> Set[str]:
    return {re.sub(r"Attribute$", "", node_text(a.child_by_field_name("name")).split(".")[-1])
            for lst in node.children if lst.type == "attribute_list" for a in lst.named_children if a.type == "attribute"}


def _simple(node: Any) -> str:
    """The name before type arguments: Baz of Baz<int>."""
    return node_text(node).split("<", 1)[0].strip() if node is not None else ""


def _root_name(node: Any) -> str:
    """The object a chain of calls starts at."""
    while node is not None and node.type in ("member_access_expression", "invocation_expression", "conditional_access_expression", "element_access_expression"):
        node = node.child_by_field_name("expression") or node.child_by_field_name("function") or node.child_by_field_name("condition") or (
            node.named_children[0] if node.named_children else None)
    return _simple(node) if node is not None and node.type in ("identifier", "generic_name") else ""


@lru_cache(maxsize=4096)
def read_file(text: str) -> CSharpFile:
    tree = tree_sitter_parser("tree_sitter_c_sharp").parse(text.encode("utf-8", "replace"))
    out = CSharpFile()
    source = out.source
    # node, enclosing definition, enclosing type as Outer+Inner, namespace
    todo: List[Tuple[Any, Optional[str], str, str]] = [(tree.root_node, None, "", "")]
    file_namespace = ""
    while todo:
        node, scope, owner, namespace = todo.pop()
        kind = node.type
        namespace = namespace or file_namespace
        line = node.start_point[0] + 1
        if kind in ("namespace_declaration", "file_scoped_namespace_declaration"):
            name = re.sub(r"\s+", "", node_text(node.child_by_field_name("name")))
            namespace = f"{namespace}.{name}" if namespace else name
            parts = namespace.split(".")  # code sees its own namespace and the ones around it without a using
            source.imports.extend(Import(".".join(parts[:n]), line) for n in range(len(parts), 0, -1))
            if kind == "file_scoped_namespace_declaration":
                file_namespace = namespace
        elif kind == "using_directive":
            named = [c for c in node.named_children if c.type in ("identifier", "qualified_name", "generic_name", "alias_qualified_name")]
            alias = node.child_by_field_name("name")
            if named:
                target = re.sub(r"\s+|^global::", "", _simple(named[-1]))
                source.imports.append(Import(target, line, [node_text(alias)] if alias is not None else []))
        elif kind in _TYPES:
            name = node_text(node.child_by_field_name("name"))
            if name:
                modifiers = _modifiers(node)
                source.definitions.append(Definition(name, _TYPES[kind], line, node.end_point[0] + 1, scope, _parameters(node)))
                owner = f"{owner}+{name}" if owner else name
                scope = f"{scope}.{name}" if scope else name
                out.types.append(Type(namespace, owner, "partial" in modifiers, "static" in modifiers))
        elif kind in _MEMBERS or kind == "local_function_statement":
            name = node_text(node.child_by_field_name("name"))
            if name:
                parameters = _parameters(node)
                source.definitions.append(Definition(name, "method" if kind in _MEMBERS else "function", line, node.end_point[0] + 1, scope, parameters))
                if kind == "method_declaration":
                    if _attributes(node) & TEST_ATTRIBUTES:
                        source.test_names.append(name)
                    if parameters and re.match(r"(\[[^\]]*\]\s*)*this\s", parameters[0]):
                        out.extensions.add(name)
                scope = f"{scope}.{name}" if scope else name
        elif kind == "invocation_expression":
            function = node.child_by_field_name("function")
            source.called.add(_root_name(function))
            if function is not None and function.type in ("member_access_expression", "member_binding_expression"):
                source.called.add(_simple(function.child_by_field_name("name")))
        elif kind == "object_creation_expression":
            source.called.add(_simple(node.child_by_field_name("type")).split(".")[-1])
        elif kind == "identifier":
            source.identifiers.add(node_text(node))
        todo.extend((c, scope, owner, namespace) for c in reversed(node.children))
    source.called.discard("")
    source.definitions.sort(key=lambda d: (d.start, -d.end))
    source.clean = not tree.root_node.has_error
    return out


def read_source(path: str, text: str) -> Source:
    return read_file(text).source


class Namespaces:
    """Which files declare the types and extension methods of each namespace."""

    def __init__(self, workspace_dir: str):
        self.workspace_dir = workspace_dir
        self.files: Dict[str, Tuple[int, int]] = {}
        self.declared: Dict[str, Dict[str, List[str]]] = {}
        for path in walk_files(workspace_dir, EXTENSIONS, SKIP_DIRS):
            if is_generated(path):
                continue
            self.files[path] = self._stamp(path)
            found = read_file(read_text(workspace_dir, path) or "")
            for declared in found.types:
                names = self.declared.setdefault(declared.namespace, {})
                for name in {declared.name.split("+")[-1], *(found.extensions if declared.static else ())}:
                    if path not in names.setdefault(name, []):
                        names[name].append(path)

    def _stamp(self, path: str) -> Tuple[int, int]:
        info = os.lstat(os.path.join(self.workspace_dir, path))
        return info.st_mtime_ns, info.st_size

    def current(self, path: str) -> bool:
        try:
            return self.files.get(path) == self._stamp(path)
        except OSError:
            return path not in self.files

    def uses(self, target: str, importer: str) -> List[str]:
        """Files behind `using target`: those with a type or an extension method that the importing file names."""
        names = read_file(read_text(self.workspace_dir, importer) or "").source.identifiers
        found: Dict[str, None] = {}
        space, _, last = target.rpartition(".")
        for path in self.declared.get(space, {}).get(last, []):  # using static, or an alias for a type
            found.setdefault(path)
        for name, paths in self.declared.get(target, {}).items():
            if name in names:
                found.update(dict.fromkeys(paths))
        return [p for p in found if p != importer]
