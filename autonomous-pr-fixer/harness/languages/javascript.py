"""JavaScript and TypeScript, front end and back end: npm, pnpm or yarn, and the project's own test runner.

A JavaScript test imports files relative to its own place and is found by the runner's file patterns, so the
reproduction test cannot live in `.cerberus/`. It goes beside the project's existing tests, named like them, and
is hidden from git there. The facts of the project (its directory, manifest and test command) are read once from
the base commit, so a patch to package.json cannot change how it is judged.
"""
from __future__ import annotations

import os
import posixpath
import re
import shlex
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, Iterator, List, Optional, Set, Tuple

from harness.junit import TestReport
from harness.languages import js_runner, js_source
from harness.languages.js_source import REPRO_NAME
from harness.languages.base import LanguagePack, RepoSetupPlan, code_identifiers

_PROJECT_DEPTH = 2
_AFFIX = re.compile(r"^(?P<prefix>test[-_])?(?P<stem>.+?)(?P<suffix>[._-](?:test|tests|spec))?\.(?P<ext>[cm]?[jt]sx?)$")
_FALLBACK_DIRS = ("test", "tests", "__tests__", "src", "")


def _extension(given: Optional[str], usual: str) -> str:
    """A ```js snippet in a TypeScript project becomes a TypeScript file, or the runner's patterns would miss it."""
    if given == "jsx" and usual in ("ts", "tsx"):
        return "tsx"
    return usual if given in (None, "js") else given


class JavaScriptPack(LanguagePack):
    name = "javascript"
    label = "JavaScript/TypeScript"
    extensions = js_source.SOURCE_EXTENSIONS
    image = "cerberus-sandbox:node22"
    dockerfile = "node.Dockerfile"
    fence = "typescript"
    report_suffix = ".json"
    forbidden_failures = frozenset({"ModuleNotFoundError"})
    # Testing Library and Sinon raise their own types for an expectation that does not hold.
    assertion_failures = frozenset({"AssertionError", "TestingLibraryElementError", "ExpectationError", "AssertError"})

    def __init__(self, workspace_dir: str, test_command: Optional[str] = None):
        self.workspace_dir = workspace_dir
        self.directory, self.runner = self._project(test_command)
        self.resolver = js_source.Resolver(workspace_dir, self.directory)

    # The project

    def _scripts(self, directory: str) -> Dict[str, str]:
        scripts = js_source.Resolver(self.workspace_dir, directory).package.get("scripts")
        return {k: v for k, v in scripts.items() if isinstance(v, str)} if isinstance(scripts, dict) else {}

    def _package_dirs(self) -> Iterator[str]:
        """Directories with a package.json, the root first and then the shallowest."""
        level = [""]
        for _ in range(_PROJECT_DEPTH + 1):
            below = []
            for directory in level:
                full = os.path.join(self.workspace_dir, directory)
                if os.path.isfile(os.path.join(full, "package.json")):
                    yield directory
                below += [posixpath.join(directory, d) for d in sorted(os.listdir(full))
                          if not d.startswith(".") and d not in js_source.SKIP_DIRS
                          and os.path.isdir(os.path.join(full, d)) and not os.path.islink(os.path.join(full, d))]
            level = below

    def _parse(self, command: str) -> Optional[js_runner.TestCommand]:
        inside = re.match(r"\s*cd\s+([\w@./-]+)\s*&&", command)
        return js_runner.parse_test_command(command, self._scripts(posixpath.normpath(inside.group(1)) if inside else ""))

    def _project(self, test_command: Optional[str]) -> Tuple[str, Optional[js_runner.TestCommand]]:
        directories = list(self._package_dirs())
        configured = self._parse(test_command) if test_command else None
        if configured is not None:
            return posixpath.normpath(configured.directory) if configured.directory else "", configured
        for directory in directories:
            scripts = self._scripts(directory)
            order = sorted((n for n in scripts if re.match(r"test($|[:_-])", n)), key=lambda n: (n != "test", "unit" not in n, n))
            runner = next(filter(None, (js_runner.parse_test_command(f"npm run {shlex.quote(n)}", scripts) for n in order)), None)
            if runner is None:
                known = js_source.Resolver(self.workspace_dir, directory).dependencies
                command = next((c for name, c in (("vitest", "vitest run"), ("jest", "jest"), ("mocha", "mocha")) if name in known), None)
                runner = js_runner.parse_test_command(command) if command else None
            if runner is not None:
                runner.directory = directory
                return directory, runner
        return (directories[0] if directories else ""), None

    def _install(self) -> Tuple[List[str], str]:
        def has(directory: str, *names: str) -> bool:
            return any(os.path.isfile(os.path.join(self.workspace_dir, directory, n)) for n in names)

        locks = ("package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock")
        # A workspace keeps its lock file at the root.
        where = self.directory if has(self.directory, *locks) or not has("", *locks, "package.json") else ""
        package = js_source.Resolver(self.workspace_dir, where).package
        pinned = str(package.get("packageManager") or "")
        if has(where, "pnpm-lock.yaml"):
            version = re.match(r"pnpm@(\d+\.[\w.-]+)", pinned)
            pnpm = f"npx --yes pnpm@{version.group(1)}" if version else "pnpm"  # lock files differ between versions
            manager, command = "pnpm", f"CI=true {pnpm} install --frozen-lockfile"
        elif has(where, "yarn.lock"):
            modern = has(where, ".yarnrc.yml") or re.match(r"yarn@([2-9]|\d\d)", pinned)
            manager, command = "yarn", ("corepack yarn install --immutable" if modern else "yarn install --frozen-lockfile --non-interactive")
        elif has(where, "package-lock.json", "npm-shrinkwrap.json"):
            manager, command = "npm", "npm ci --no-audit --no-fund"
        elif any(package.get(k) for k in ("dependencies", "devDependencies", "workspaces", "optionalDependencies")):
            manager, command = "npm", "npm install --no-package-lock --no-audit --no-fund"
        else:
            return [], "npm"
        return [(f"cd {shlex.quote(where)} && " if where else "") + command], manager

    def setup_plan(self, sandbox: Any) -> RepoSetupPlan:
        install, manager = self._install()
        if self.runner is None:
            tests = [s for n, s in self._scripts(self.directory).items() if n.startswith("test")]
            other = next(filter(None, map(js_runner.unsupported_runner, tests)), None)
            reason = (f"The test script uses {other}, which is not supported" if other else "No supported test runner was found in package.json")
            return RepoSetupPlan(install, "", manager, "unknown", f"{reason}; supported are Jest, Vitest, Mocha and node --test.")
        return RepoSetupPlan(install, str(self.runner), manager, self.runner.kind,
                             f"Detected {manager} and {self.runner.kind}" + (f" in {self.directory}/" if self.directory else "") + "."
                             + (f" The test script starts tests {self.runner.others + 1} times; one of these runs is used." if self.runner.others else ""))

    def excluded_paths(self) -> List[str]:
        return ["node_modules/", f"*{REPRO_NAME}*"]

    # Running tests

    def _command(self, sandbox: Any, runner: js_runner.TestCommand, report_path: str, only_file: Optional[str] = None) -> str:
        for path, source in js_runner.reporter_files(runner.kind).items():
            sandbox.write_file(path, source)
        return js_runner.shell_command(runner.reporting_to(f'"$CERBERUS_DIR/{posixpath.basename(report_path)}"', only_file))

    def suite_command(self, sandbox: Any, test_command: str, report_path: str) -> Optional[Tuple[str, str]]:
        runner = self._parse(test_command)
        return (self._command(sandbox, runner, report_path), report_path) if runner else None

    def reproduction_command(self, sandbox: Any, test_path: str, report_path: str) -> str:
        """Run one test file the way the project runs its tests."""
        if self.runner is None:
            raise ValueError(self.setup_plan(sandbox).reason)
        inside = posixpath.relpath(test_path, posixpath.normpath(self.runner.directory or "."))
        return self._command(sandbox, self.runner, report_path, inside)

    def parse_report(self, sandbox: Any, data: bytes, exit_code: int) -> TestReport:
        return js_runner.parse_report(data, exit_code, sandbox.workspace_dir)

    # The reproduction test

    def _test_files(self) -> Iterator[str]:
        inside = f"{self.directory}/" if self.directory else ""
        for path in js_source.source_files(self.workspace_dir):
            if path.startswith(inside) and path.endswith(js_source.SCRIPT_EXTENSIONS) and js_source.is_test_path(path) and not js_source.is_test_setup(path):
                named = _AFFIX.match(path.rsplit("/", 1)[-1])
                if (named and (named.group("prefix") or named.group("suffix"))) or js_source.read_source(
                        path, js_source.read_text(self.workspace_dir, path) or "").test_names:
                    yield path

    def reproduction_path(self, workspace_dir: str, test_code: str, hint: str = "") -> str:
        """Beside the tests that import the way this one does: the first place where all its relative imports exist."""
        styles: Dict[str, Counter] = defaultdict(Counter)
        for path in self._test_files():
            directory, _, name = path.rpartition("/")
            m = _AFFIX.match(name)
            if m:
                styles[directory][(m.group("prefix") or "", m.group("suffix") or "", m.group("ext"))] += 1
        hint_dir, _, hint_name = hint.replace("\\", "/").rpartition("/")
        own = _AFFIX.match(hint_name)
        extension = own.group("ext") if own else None
        everywhere: Counter = sum(styles.values(), Counter())
        usual = everywhere.most_common(1)[0][0] if everywhere else ("", ".test", "js")

        places = sorted(styles, key=lambda d: (-sum(styles[d].values()), d))
        places += [d for d in (posixpath.normpath(posixpath.join(self.directory, f)) for f in _FALLBACK_DIRS)
                   if d not in places and os.path.isdir(os.path.join(workspace_dir, d))]
        if hint_dir and os.path.isdir(os.path.join(workspace_dir, hint_dir)):
            places = [posixpath.normpath(hint_dir), *(p for p in places if p != posixpath.normpath(hint_dir))]
        candidates = []
        for place in places or [self.directory]:
            place = "" if place == "." else place
            prefix, suffix, ext = styles[place].most_common(1)[0][0] if styles.get(place) else usual
            if hint_dir and place == hint_dir and own and not styles.get(place):
                prefix, suffix = own.group("prefix") or "", own.group("suffix") or ""
            kept = extension if place == hint_dir else _extension(extension, ext)
            name = f"{prefix}{REPRO_NAME}{suffix}.{kept or ext}"
            if not js_source.is_test_path(posixpath.join(place, name)):
                name = f"{REPRO_NAME}.test.{kept or ext}"
            candidates.append(posixpath.join(place, name))
        relative = [i.source for i in js_source.read_source(candidates[0], test_code).imports if i.source.startswith(".")]
        return next((c for c in candidates if all(self.resolver.resolve(s, c) for s in relative)), candidates[0])

    def syntax_error(self, test_code: str, test_path: str) -> Optional[str]:
        return None  # the runner says so: Tree-sitter can lag behind new syntax

    def repository_symbols(self, workspace_dir: str) -> Set[str]:
        names: Set[str] = set()
        for path in js_source.source_files(workspace_dir):
            if js_source.is_test_path(path):
                continue
            names.add(js_source.module_name(path))
            names.update(d.name for d in js_source.read_source(path, js_source.read_text(workspace_dir, path) or "").definitions
                         if d.parent is None or d.kind == "method")
        return names

    def check_test_relevance(self, test_code: str, workspace_dir: str, issue_text: str,
                             repo_symbols: Optional[Set[str]], test_path: str) -> Optional[str]:
        source = js_source.read_source(test_path, test_code)
        local = [(i, self.resolver.resolve(i.source, test_path)) for i in source.imports]
        missing = [i.source for i, found in local if found is None and i.source.startswith(".")]
        if missing:
            return f"{', '.join(missing)} does not exist in the repository for a test at {test_path}"
        files = [found for _, found in local if found]
        if not files:
            return "the test does not import any module from the repository"
        referenced = source.identifiers | {js_source.module_name(f) for f in files}
        symbols = repo_symbols if repo_symbols is not None else self.repository_symbols(workspace_dir)
        for path in self.referenced_files(issue_text, workspace_dir):
            issue_text = issue_text.replace(path, " ")  # a file the issue points to is no name the test has to use
        named = code_identifiers(issue_text) & symbols
        if named:
            if referenced & named:
                return None
            return f"the test does not reference any repository symbol named in the issue ({', '.join(sorted(named))})"
        if source.called & {name for i, found in local if found for name in i.names}:
            return None
        return "the test imports repository code but never calls it"

    def location_kind(self, location: Optional[str], workspace_dir: str, test_path: str) -> str:
        if not location:
            return "unknown"
        path = js_runner.workspace_path(location, workspace_dir)
        if path == test_path:
            return "test"
        if "node_modules" in path.split("/") or posixpath.isabs(path):
            return "external"
        return "repo" if os.path.isfile(os.path.join(workspace_dir, path)) else "external"

    # Source code

    def looks_like_test(self, path: str) -> bool:
        return js_source.is_test_path(path)

    def is_tooling(self, path: str) -> bool:
        return bool(re.search(r"(^|/)(\.[^/]+|[^/]+\.config|gulpfile|gruntfile)\.[cm]?[jt]s$", path, re.IGNORECASE))

    def test_names(self, path: str, source: str) -> List[str]:
        return js_source.read_source(path, source).test_names

    def definition_pattern(self, name: str) -> str:
        return rf"^\s*(export\s+)?(default\s+)?(declare\s+)?(abstract\s+)?(async\s+)?(function\s*\*?|class|const|let|var|interface|type|enum)\s+{re.escape(name)}\b"

    def module_files(self, name: str, paths: Iterable[str]) -> List[str]:
        want = re.sub(r"^(\.{1,2}/|[@~]/)+|\.[cm]?[jt]sx?$|\.vue$|\.svelte$", "", name)
        return [p for p in paths if f"/{re.sub(r'(/index)?[.][a-z]+$', '', p)}".endswith(f"/{want}")]

    def referenced_files(self, text: str, workspace_dir: str) -> List[str]:
        """Paths as the issue or a stack trace writes them; '@scope/pkg.js' and URLs do not name repository files."""
        found = []
        for match in re.finditer(r"(?:/workspace/)?((?:[\w@.()\[\]-]+/)*[\w@.\[\]-]+\.(?:[cm]?[jt]sx?|vue|svelte))\b", text):
            path = re.sub(r"^(\.{1,2}/)+", "", match.group(1).lstrip("("))
            if "node_modules" not in path.split("/") and path not in found:
                found.append(path)
        return found

    def stack_traces(self, text: str) -> List[str]:
        return re.findall(r"(?m)^.*(?:Error|Exception)\b.*(?:\n\s+at .+)+", text)

    def package_manager(self, workspace_dir: str) -> str:
        return self._install()[1]

    def changed_symbols(self, sandbox: Any, ranges: Dict[str, Dict[str, List[Tuple[int, int]]]]) -> Dict[str, Dict[str, object]]:
        base = getattr(sandbox, "base_commit", None) or "HEAD"
        result: Dict[str, Dict[str, object]] = {}
        for path, sides in ranges.items():
            texts = []
            if sides.get("old"):
                blob = sandbox.exec(f"git cat-file blob {shlex.quote(f'{base}:{path}')}")
                texts.append((blob.stdout if blob.exit_code == 0 else None, sides["old"]))
            if sides.get("new"):
                texts.append((js_source.read_text(sandbox.workspace_dir, path), sides["new"]))
            symbols: Set[str] = set()
            for text, changed in texts:
                definitions = js_source.read_source(path, text).definitions if text is not None else []
                for line in (n for first, last in changed for n in range(first, last + 1)):
                    around = [d for d in definitions if d.start <= line <= d.end]
                    symbols.add(min(around, key=lambda d: d.end - d.start).qualified_name if around else "<module>")
            result[path] = {"symbols": sorted(symbols), "parsed": all(t is not None for t, _ in texts)}
        return result
