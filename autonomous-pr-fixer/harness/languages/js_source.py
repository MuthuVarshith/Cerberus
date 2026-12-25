"""JavaScript and TypeScript source files, read with Tree-sitter: nothing from the repository is executed."""
from __future__ import annotations

import json
import os
import posixpath
import re
from functools import lru_cache
from typing import Any, Dict, Iterator, List, Optional, Tuple

from harness.languages.source import SKIP_DIRS, Definition, Import, Source, node_text as _text, read_text, walk_files

REPRO_NAME = "cerberus-reproduce"  # in the file name of every reproduction test Cerberus places
SCRIPT_EXTENSIONS = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")
#: Single-file components: the code is in their <script> blocks.
COMPONENT_EXTENSIONS = (".vue", ".svelte")
CODE_EXTENSIONS = SCRIPT_EXTENSIONS + COMPONENT_EXTENSIONS
STYLE_EXTENSIONS = (".css", ".scss", ".sass", ".less")
#: Pages, templates and styles: a front-end bug can be in one of them, but no test imports a name from them.
MARKUP_EXTENSIONS = (".html", ".htm") + STYLE_EXTENSIONS
SOURCE_EXTENSIONS = CODE_EXTENSIONS + MARKUP_EXTENSIONS

_TEST_DIRS = frozenset({"test", "tests", "testing", "__tests__", "__test__", "spec", "specs", "e2e", "cypress", "__mocks__", "__snapshots__", "__fixtures__"})
_TEST_NAME = re.compile(r"(^|[._-])(test|tests|spec)\.([cm]?[jt]sx?)$|^test[-_].+\.[cm]?[jt]sx?$")
_TEST_SETUP = re.compile(r"^((jest|vitest|vite|karma|playwright|cypress)(-base)?\.(conf|config|setup|workspace|projects)\..+|\.mocharc(\..+)?|setup-?tests?\.[cm]?[jt]sx?"
                         r"|(jest|vitest|test)[.-]setup\.[cm]?[jt]sx?)$", re.IGNORECASE)
_SCRIPT_BLOCK = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.DOTALL | re.IGNORECASE)


def is_test_setup(path: str) -> bool:
    """Files that change how other tests run, as conftest.py does for pytest."""
    parts = path.split("/")  # Jest and Vitest put files of __mocks__/ in place of real modules, without a test asking
    return bool(_TEST_SETUP.match(parts[-1])) or "__mocks__" in parts[:-1]


def is_test_path(path: str) -> bool:
    """Whether a JavaScript project counts this file as part of its tests."""
    parts = path.split("/")
    if not (path.endswith(SOURCE_EXTENSIONS + (".snap",)) or is_test_setup(path)):
        return False
    return any(p in _TEST_DIRS for p in parts[:-1]) or bool(_TEST_NAME.search(parts[-1])) or is_test_setup(path)


@lru_cache(maxsize=None)
def _parser(dialect: str) -> Any:
    from tree_sitter import Language, Parser
    if dialect == "javascript":
        import tree_sitter_javascript
        return Parser(Language(tree_sitter_javascript.language()))
    import tree_sitter_typescript
    return Parser(Language(tree_sitter_typescript.language_tsx() if dialect == "tsx" else tree_sitter_typescript.language_typescript()))


def _script_text(path: str, text: str) -> Tuple[str, str]:
    """(dialect, code) of a file. In a component everything outside its scripts is blanked, so that lines keep their numbers."""
    if path.endswith(COMPONENT_EXTENSIONS):
        out, at, dialect = [], 0, "tsx"
        for block in _SCRIPT_BLOCK.finditer(text):
            out += [re.sub(r"[^\n]", " ", text[at:block.start(2)]), block.group(2)]
            at = block.end(2)
            if re.search(r"lang\s*=\s*[\"']ts[\"']", block.group(1)):
                dialect = "typescript"
        return dialect, "".join(out)
    if path.endswith((".ts", ".mts", ".cts")):
        return "typescript", text
    return ("tsx" if path.endswith(".tsx") else "javascript"), text


_FUNCTIONS = {"arrow_function", "function_expression", "generator_function", "function"}
_DECLARATIONS = {"function_declaration": "function", "generator_function_declaration": "function", "function_signature": "function",
                 "class_declaration": "class", "abstract_class_declaration": "class", "interface_declaration": "type",
                 "type_alias_declaration": "type", "enum_declaration": "type"}
_TEST_CALLS = {"it", "test"}


def _string(node: Any) -> Optional[str]:
    if node is None or node.type not in ("string", "template_string") or any(c.type == "template_substitution" for c in node.children):
        return None
    return _text(node)[1:-1]


def _parameters(node: Any) -> List[str]:
    params = node.child_by_field_name("parameters")
    if params is None:
        single = node.child_by_field_name("parameter")
        return [_text(single)] if single is not None else []
    return [_text(p)[:60] for p in params.named_children if p.type != "comment"]


def _bound_names(node: Any) -> List[str]:
    """Identifiers a pattern or an import clause binds."""
    found: List[str] = []
    todo = [node]
    while todo:
        n = todo.pop()
        if n.type in ("identifier", "shorthand_property_identifier_pattern", "type_identifier"):
            found.append(_text(n))
        elif n.type == "import_specifier":
            todo.append(n.child_by_field_name("alias") or n.child_by_field_name("name"))
        elif n.type == "pair_pattern":
            todo.append(n.child_by_field_name("value"))
        elif n.type == "assignment_pattern":
            todo.append(n.child_by_field_name("left"))
        else:
            todo.extend(n.named_children)
    return found


_RULE = re.compile(r"/\*.*?\*/|(?<![:\w])//[^\n]*|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|[{};]", re.DOTALL)
_ELEMENT = re.compile(r"<(?P<tag>[A-Za-z][\w-]*)\b(?:[^<>\"']|\"[^\"]*\"|'[^']*')*?\sid\s*=\s*[\"'](?P<id>[\w:.-]+)[\"']")

_COMMENT = re.compile(r"/\*.*?\*/|<!--.*?-->", re.DOTALL)
_STYLE_LINK = re.compile(r"""@(?:import|use|forward)\s+(?:url\(\s*)?["']?([^"')\s;]+)""")
_PAGE_LINK = re.compile(r"""<(?:link\b[^<>]*?\shref|script\b[^<>]*?\ssrc)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
#: How an Angular component names its template and style sheets.
_COMPONENT_FILES = {"templateUrl", "styleUrl", "styleUrls"}


def _link(target: str, line: int) -> List[Import]:
    """A file a page, style sheet or component names. Without a leading slash it is beside the file that names it; other sites are left out."""
    target = re.split(r"[?#]", target)[0]
    if not target or target.startswith("//") or re.match(r"[A-Za-z][\w+.-]*:|[{$]", target):
        return []
    return [Import(target if target[0] in "./" else f"./{target}", line)]


def _links(pattern: "re.Pattern[str]", text: str) -> List[Import]:
    code = _COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), text)
    return [i for m in pattern.finditer(code) for i in _link(m.group(1), code.count("\n", 0, m.start()) + 1)]


def _read_styles(text: str) -> Source:
    """The rules of a style sheet, each named by its selector. Indented Sass has no braces, so it yields none."""
    out, open_rules, begin = Source(), [], 0
    for token in _RULE.finditer(text):
        mark = token.group()
        if mark == "{":
            raw = re.sub(r"/\*.*?\*/|(?<!:)//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group()), text[begin:token.start()], flags=re.DOTALL)
            start = text.count("\n", 0, begin + len(raw) - len(raw.lstrip())) + 1
            open_rules.append((" ".join(raw.split())[:120], start))
        elif mark == "}" and open_rules:
            name, start = open_rules.pop()
            if name and not name.endswith("#"):  # `#{...}` is a Sass expression
                out.definitions.append(Definition(name, "rule", start, text.count("\n", 0, token.start()) + 1, " ".join(n for n, _ in open_rules if n) or None))
        elif mark not in ("{", "}", ";"):
            continue
        begin = token.end()
    out.definitions.sort(key=lambda d: (d.start, -d.end))
    out.imports = _links(_STYLE_LINK, text)
    return out


def _read_page(text: str) -> Source:
    """The elements of a page or template that have an id. Where they end is not worked out: templates are not plain HTML."""
    out = Source()
    for element in _ELEMENT.finditer(text):
        first, last = (text.count("\n", 0, at) + 1 for at in element.span())
        out.definitions.append(Definition(element.group("id"), "element", first, last))
    out.imports = _links(_PAGE_LINK, text)
    return out


class _Reader:
    def __init__(self) -> None:
        self.out = Source()

    def add(self, name: str, kind: str, node: Any, parent: Optional[str], function: Any = None) -> str:
        definition = Definition(name, kind, node.start_point[0] + 1, node.end_point[0] + 1, parent,
                                _parameters(function) if function is not None else [])
        self.out.definitions.append(definition)
        return definition.qualified_name

    def assigned(self, target: Any, value: Any, node: Any, parent: Optional[str]) -> Optional[str]:
        """Name a function, class or value assigned to a variable, an export or a prototype."""
        if target.type == "member_expression":
            path = _text(target).split(".")
            owner = [p for p in path[:-1] if p not in ("module", "exports", "prototype", "this")]
            name, parent = path[-1], (owner[-1] if owner and "prototype" in path else parent)
            if name in ("exports", "default") or not re.fullmatch(r"[\w$]+", name) or (owner and "prototype" not in path):
                return None
        elif target.type in ("identifier", "property_identifier", "private_property_identifier"):
            name = _text(target)
        else:
            return None
        if value is not None and value.type in _FUNCTIONS:
            return self.add(name, "method" if parent and "prototype" in _text(target) else "function", node, parent, value)
        if value is not None and value.type == "class":
            return self.add(name, "class", node, parent)
        if parent is None:
            return self.add(name, "value", node, None)
        return None

    def visit(self, node: Any, parent: Optional[str], in_class: bool = False, depth: int = 0) -> None:
        todo: List[Tuple[Any, Optional[str], bool, int]] = [(node, parent, in_class, depth)]
        while todo:
            n, scope, klass, nested = todo.pop()
            inner, inner_class, inner_nested = scope, False, nested
            kind = n.type
            if kind in _DECLARATIONS:
                name = _text(n.child_by_field_name("name"))
                if name:
                    what = _DECLARATIONS[kind]
                    inner = self.add(name, what, n, scope, n if what == "function" else None)
                    inner_class, inner_nested = what == "class", nested + 1
            elif kind == "class_body":
                inner_class = True
            elif kind in ("method_definition", "public_field_definition", "field_definition"):
                name = _text(n.child_by_field_name("name") or n.child_by_field_name("property"))
                value = n.child_by_field_name("value")
                if name and (kind == "method_definition" or (value is not None and value.type in _FUNCTIONS)):
                    inner = self.add(name, "method" if klass else "function", n, scope, n if kind == "method_definition" else value)
                    inner_nested = nested + 1
            elif kind == "variable_declarator":
                value = n.child_by_field_name("value")
                self.required(n.child_by_field_name("name"), value)
                if nested == 0 or (value is not None and value.type in _FUNCTIONS):
                    named = self.assigned(n.child_by_field_name("name"), value, n, scope)
                    if named and value is not None and value.type in _FUNCTIONS | {"class"}:
                        inner, inner_nested = named, nested + 1
            elif kind == "assignment_expression" and nested == 0:
                value = n.child_by_field_name("right")
                named = self.assigned(n.child_by_field_name("left"), value, n, scope) if n.child_by_field_name("left").type == "member_expression" else None
                if named and value is not None and value.type in _FUNCTIONS | {"class"}:
                    inner, inner_nested = named, nested + 1
            elif kind == "pair" and nested == 0:
                value = n.child_by_field_name("value")
                key = n.child_by_field_name("key")
                if value is not None and value.type in _FUNCTIONS and key is not None and key.type == "property_identifier":
                    inner, inner_nested = self.add(_text(key), "function", n, scope, value), nested + 1
            elif kind in ("import_statement", "export_statement"):
                source = _string(n.child_by_field_name("source"))
                if source is not None:
                    clause = [c for c in n.named_children if c.type == "import_clause"]
                    self.out.imports.append(Import(source, n.start_point[0] + 1, _bound_names(clause[0]) if clause else []))
            elif kind in ("call_expression", "new_expression"):
                self.call(n)
            elif kind in ("jsx_opening_element", "jsx_self_closing_element"):
                self.out.called.add(_text(n.child_by_field_name("name")).split(".")[0])
            if kind == "pair" and _text(n.child_by_field_name("key")) in _COMPONENT_FILES:
                value = n.child_by_field_name("value")
                for item in value.named_children if value.type == "array" else [value]:
                    self.out.imports.extend(_link(_string(item) or "", item.start_point[0] + 1))
            if kind in ("identifier", "property_identifier", "type_identifier", "shorthand_property_identifier", "shorthand_property_identifier_pattern"):
                self.out.identifiers.add(_text(n))
            if inner_nested == nested and kind in _FUNCTIONS:
                inner_nested = nested + 1
            todo.extend((c, inner, inner_class, inner_nested) for c in reversed(n.children))

    def required(self, target: Any, value: Any) -> None:
        """const x = require('y'), also with `.z` or `await import('y')`."""
        while value is not None and value.type in ("member_expression", "await_expression"):
            value = value.child_by_field_name("object") if value.type == "member_expression" else next(iter(value.named_children), None)
        if value is None or value.type != "call_expression" or target is None:
            return
        if _text(value.child_by_field_name("function")) not in ("require", "import"):
            return
        arguments = value.child_by_field_name("arguments")
        source = _string(arguments.named_children[0]) if arguments is not None and arguments.named_children else None
        if source is not None:
            self.out.imports.append(Import(source, value.start_point[0] + 1, _bound_names(target)))

    def call(self, node: Any) -> None:
        function = node.child_by_field_name("function") or node.child_by_field_name("constructor")
        if function is None:
            return
        name = _text(function)
        arguments = node.child_by_field_name("arguments")
        first = arguments.named_children[0] if arguments is not None and arguments.named_children else None
        if name in ("require", "import") and first is not None and _string(first) is not None:
            line = node.start_point[0] + 1
            if not any(i.line == line and i.source == _string(first) for i in self.out.imports):
                self.out.imports.append(Import(_string(first) or "", line))
        while function.type == "member_expression":
            function = function.child_by_field_name("object")
        self.out.called.add(_text(function) if function.type == "identifier" else "")
        if name.split(".")[0] in _TEST_CALLS and _string(first) is not None:
            self.out.test_names.append(_string(first) or "")


def read_source(path: str, text: str) -> Source:
    if path.endswith(MARKUP_EXTENSIONS):
        return _read_styles(text) if path.endswith(STYLE_EXTENSIONS) else _read_page(text)
    dialect, code = _script_text(path, text)
    tree = _parser(dialect).parse(code.encode("utf-8", "replace"))
    reader = _Reader()
    reader.visit(tree.root_node, None)
    out = reader.out
    out.definitions.sort(key=lambda d: (d.start, -d.end))
    out.clean = not tree.root_node.has_error
    return out


def is_generated(path: str) -> bool:
    return bool(re.search(r"\.min\.([cm]?js|css)$|\.d\.[cm]?ts$", path))


def source_files(workspace_dir: str) -> Iterator[str]:
    """Source files a person writes, in a fixed order: no dependencies, build output, minified code or type declarations."""
    return (path for path in walk_files(workspace_dir, SOURCE_EXTENSIONS) if not is_generated(path))


def module_name(path: str) -> str:
    """What people call a file: its name, or its directory's for an index file."""
    parts = path.split("/")
    stem = parts[-1].split(".")[0]
    return parts[-2] if stem == "index" and len(parts) > 1 else stem


_PACKAGE_DEPTH = 3


class Resolver:
    """Finds the repository file an import names. Packages from node_modules resolve to None."""

    def __init__(self, workspace_dir: str, project_dir: str = ""):
        self.workspace_dir = workspace_dir
        self.project_dir = project_dir
        self.package = self.json(posixpath.join(project_dir, "package.json"))
        self.dependencies = {name for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
                             for name in (self.package.get(key) if isinstance(self.package.get(key), dict) else {})}
        self._packages: Optional[Dict[str, str]] = None
        self._options: Dict[str, Tuple[Optional[str], Dict[str, List[Any]]]] = {}

    def json(self, path: str) -> Dict[str, Any]:
        text = read_text(self.workspace_dir, path) or ""
        for candidate in (text, re.sub(r",(\s*[}\]])", r"\1", re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m.group(1) or "", text, flags=re.DOTALL))):
            try:  # tsconfig.json may have comments and trailing commas
                data = json.loads(candidate)
                return data if isinstance(data, dict) else {}
            except (ValueError, RecursionError):
                continue
        return {}

    @property
    def packages(self) -> Dict[str, str]:
        """The repository's own packages: name and directory. A monorepo's packages import each other by name."""
        if self._packages is None:
            self._packages = {}
            level = [""]
            for _ in range(_PACKAGE_DEPTH + 1):
                below = []
                for directory in level:
                    name = self.json(posixpath.join(directory, "package.json")).get("name")
                    if isinstance(name, str):
                        self._packages.setdefault(name, directory)
                    full = os.path.join(self.workspace_dir, directory)
                    below += [posixpath.join(directory, e.name) for e in sorted(os.scandir(full), key=lambda e: e.name)
                              if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name not in SKIP_DIRS]
                level = below
        return self._packages

    def _paths(self, directory: str) -> Tuple[Optional[str], Dict[str, List[Any]]]:
        """baseUrl and paths of a directory's tsconfig.json."""
        if directory not in self._options:
            options = self.json(posixpath.join(directory, "tsconfig.json")).get("compilerOptions")
            options = options if isinstance(options, dict) else {}
            base, paths = options.get("baseUrl"), options.get("paths")
            self._options[directory] = (base if isinstance(base, str) else None,
                                        {k: v for k, v in paths.items() if isinstance(v, list)} if isinstance(paths, dict) else {})
        return self._options[directory]

    def file(self, path: str) -> Optional[str]:
        norm = posixpath.normpath(path)
        if norm.startswith("..") or norm.startswith("/") or "node_modules" in norm.split("/"):
            return None
        stem = re.sub(r"\.([cm]?)jsx?$", "", norm)  # TypeScript writes './x.js' for x.ts
        tries = [norm, *(norm + e for e in CODE_EXTENSIONS + (".json",))]
        main = self.json(posixpath.join(norm, "package.json")).get("main")
        if isinstance(main, str):  # require('../..') means the package there
            tries += [posixpath.normpath(posixpath.join(norm, main + e)) for e in ("", ".js")]
        tries += [f"{norm}/index{e}" for e in CODE_EXTENSIONS]
        tries += [stem + e for e in (".ts", ".tsx", ".mts", ".cts")] if stem != norm else []
        for candidate in tries:
            full = os.path.join(self.workspace_dir, *candidate.split("/"))
            if not candidate.startswith("..") and os.path.isfile(full) and not os.path.islink(full):
                return posixpath.normpath(candidate)
        return None

    def resolve(self, source: str, importer: str) -> Optional[str]:
        if source.startswith("."):
            path = posixpath.join(posixpath.dirname(importer), source)
            if importer.endswith(STYLE_EXTENSIONS):  # Sass leaves out the extension and the underscore of a partial
                folder, name = posixpath.split(path)
                return next(filter(None, (self.file(posixpath.join(folder, n + e)) for e in ("", *STYLE_EXTENSIONS) for n in (name, f"_{name}"))), None)
            return self.file(path)
        inside = [d for d in self.packages.values() if not d or importer.startswith(f"{d}/")]
        roots = list(dict.fromkeys([max(inside, key=len, default=self.project_dir), self.project_dir]))
        if source.startswith("/"):  # from the root of the site, which is the project or its folder of static files
            return next(filter(None, (self.file(posixpath.join(root, base, source[1:])) for root in roots for base in ("", "public", "static", "src"))), None)
        for root in roots:
            base_url, aliases = self._paths(root)
            for pattern, targets in aliases.items():
                head, star, _ = pattern.partition("*")
                if source == pattern or (star and source.startswith(head)):
                    for target in targets:
                        found = self.file(posixpath.join(root, base_url or ".", str(target).replace("*", source[len(head):])))
                        if found:
                            return found
        package = "/".join(source.split("/")[:2 if source.startswith("@") else 1])
        if package in self.packages:
            return self._entry(self.packages[package], source[len(package):].lstrip("/"))
        if package in self.dependencies:
            return None
        bare = re.sub(r"^[@~#]/", "", source)
        for root in roots:
            base_url = self._paths(root)[0]
            for base in ([base_url] if base_url else []) + (["src", "."] if bare != source else ["."] if "/" in source else []):
                found = self.file(posixpath.join(root, base, bare))
                if found:
                    return found
        return None

    def _entry(self, directory: str, subpath: str) -> Optional[str]:
        """One of the repository's packages imported by name. Its entry may be build output, which package.json still marks as local."""
        package = self.json(posixpath.join(directory, "package.json"))
        tries = [subpath, f"src/{subpath}"] if subpath else [str(package.get(k)) for k in ("source", "module", "main") if package.get(k)] + ["src/index", "index"]
        for candidate in tries:
            found = self.file(posixpath.join(directory, candidate))
            if found:
                return found
        return posixpath.join(directory, "package.json")
