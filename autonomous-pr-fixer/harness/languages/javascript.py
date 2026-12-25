"""JavaScript, TypeScript, HTML and CSS, front end and back end: npm, pnpm or yarn, and the project's own test runner.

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
from harness.languages.base import RepoSetupPlan, code_identifiers
from harness.languages.source_pack import SourcePack

_PROJECT_DEPTH = 2
_AFFIX = re.compile(r"^(?P<prefix>test[-_])?(?P<stem>.+?)(?P<suffix>[._-](?:test|tests|spec))?\.(?P<ext>[cm]?[jt]sx?)$")
_FALLBACK_DIRS = ("test", "tests", "__tests__", "src", "")
_BROWSER_TESTS = "@playwright/test"
BROWSER_IMAGE = "cerberus-sandbox:node22-browser"
_SUPPORTED = "Jest, Vitest, Mocha, node --test, Angular's ng test and Playwright"
#: How a test uses a component or an injected class without calling it: Angular's TestBed, and Testing Library or Vue's test utils.
_USES_CLASS = re.compile(r"\b(?:createComponent|createComponentFactory|createServiceFactory|inject|render|mount|shallowMount)\(\s*(\w+)")
#: A page of the project: a path, a local address, or a name the test works out. Other sites are not reachable.
_OPENS_PAGE = re.compile(r"""\.goto\(\s*(?:(?P<quote>["'`])(?!https?://(?!localhost\b|127\.0\.0\.1\b)|data:|about:)|[A-Za-z_$])""")


def _extension(given: Optional[str], usual: str) -> str:
    """A ```js snippet in a TypeScript project becomes a TypeScript file, or the runner's patterns would miss it."""
    if given == "jsx" and usual in ("ts", "tsx"):
        return "tsx"
    return usual if given in (None, "js") else given


class JavaScriptPack(SourcePack):
    name = "javascript"
    label = "JavaScript/TypeScript"
    extensions = js_source.SOURCE_EXTENSIONS
    markup = js_source.MARKUP_EXTENSIONS
    image = "cerberus-sandbox:node22"
    dockerfile = "node.Dockerfile"
    fence = "typescript"
    report_suffix = ".json"
    manifests = ("package.json",)
    build_files = ("package.json", "angular.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock")
    snippets = {"javascript": "reproduce.test.js", "typescript": "reproduce.test.ts",
                **{e: f"reproduce.test.{e}" for e in ("js", "ts", "cjs", "mjs", "cts", "mts", "jsx", "tsx")}}
    snippet_test = re.compile(r"^[ \t]*(?:it|test)(?:\.\w+)*[ \t]*\(", re.MULTILINE)
    snippet_help = ("For a JavaScript or TypeScript project, use a ```` ```js ```` or ```` ```ts ```` block with an `it(...)` or `test(...)` call "
                    "instead. It runs with the project's own test runner, beside its existing tests, so import files as those tests do.")
    example_source = "src/parser.ts"
    example_test = "test/parser.test.ts"
    scratch_suffixes = (".js", ".mjs", ".cjs", ".ts")
    forbidden_failures = frozenset({"ModuleNotFoundError"})
    # Testing Library and Sinon raise their own types for an expectation that does not hold.
    assertion_failures = frozenset({"AssertionError", "TestingLibraryElementError", "ExpectationError", "AssertError"})

    def __init__(self, workspace_dir: str, test_command: Optional[str] = None):
        super().__init__(workspace_dir, test_command)
        self._angular: Dict[str, Dict[str, Any]] = {}
        self.directory, self.runner = self._project(test_command)
        self.resolver = js_source.Resolver(workspace_dir, self.directory)
        if self.runner is not None and self.runner.kind in js_runner.BROWSER_KINDS:
            self.image, self.dockerfile = BROWSER_IMAGE, "browser.Dockerfile"

    is_test_path = staticmethod(js_source.is_test_path)
    is_test_setup = staticmethod(js_source.is_test_setup)
    is_generated = staticmethod(js_source.is_generated)
    read_source = staticmethod(js_source.read_source)
    module_name = staticmethod(js_source.module_name)

    @classmethod
    def is_project(cls, workspace_dir: str) -> bool:
        return os.path.isfile(os.path.join(workspace_dir, "package.json"))

    def resolve(self, source: str, importer: str) -> List[str]:
        found = self.resolver.resolve(source, importer)
        return [found] if found else []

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
        directory = posixpath.normpath(inside.group(1)) if inside else ""
        return self._complete(js_runner.parse_test_command(command, self._scripts(directory)), directory)

    def _complete(self, runner: Optional[js_runner.TestCommand], directory: str) -> Optional[js_runner.TestCommand]:
        """What the command alone does not say: which runner `ng test` starts, and which browser Playwright may use."""
        if runner is None or runner.kind not in (js_runner.ANGULAR, js_runner.PLAYWRIGHT):
            return runner
        if runner.kind == js_runner.PLAYWRIGHT:
            config = self._playwright_config(directory)
            if re.search(r"firefox|webkit|safari", config, re.IGNORECASE) and re.search(r"name:\s*[\"']chromium[\"']", config) \
                    and not any(o.startswith("--project") for o in runner.options):
                runner.options.append("--project=chromium")  # the sandbox has no other browser
            return runner
        if directory not in self._angular:  # read once, before the patch
            projects = js_source.Resolver(self.workspace_dir, directory).json("angular.json").get("projects")
            self._angular[directory] = {name: target for name, project in (projects.items() if isinstance(projects, dict) else ())
                                        if isinstance(project, dict)
                                        for target in [(project.get("architect") or project.get("targets") or {}).get("test")] if isinstance(target, dict)}
        targets = self._angular[directory]
        name = runner.program[2] if len(runner.program) > 2 else next(iter(targets), "")
        target = targets.get(name, {})
        options = target.get("options") if isinstance(target.get("options"), dict) else {}
        package, _, builder = str(target.get("builder") or "").rpartition(":")
        if builder == "karma" or (builder == "unit-test" and options.get("runner") == "karma"):
            runner.kind, runner.webpack = js_runner.KARMA, package == "@angular-devkit/build-angular"
            own = options.get("karmaConfig" if builder == "karma" else "runnerConfig")
            runner.karma_option = "--karma-config" if builder == "karma" else "--runner-config"
            runner.karma_config = own if isinstance(own, str) else ""
        elif builder != "unit-test":
            return None  # another package's builder
        if len(runner.program) < 3 and len(targets) > 1:
            runner.program, runner.others = [*runner.program, name], runner.others + len(targets) - 1
        return runner

    def _playwright_config(self, directory: str) -> str:
        return next(filter(None, (js_source.read_text(self.workspace_dir, posixpath.join(directory, f"playwright.config.{e}"))
                                  for e in ("ts", "js", "mjs", "cjs", "mts", "cts"))), "")

    def _project(self, test_command: Optional[str]) -> Tuple[str, Optional[js_runner.TestCommand]]:
        directories = list(self._package_dirs())
        configured = self._parse(test_command) if test_command else None
        if configured is not None:
            return posixpath.normpath(configured.directory) if configured.directory else "", configured
        for directory in directories:
            scripts = self._scripts(directory)
            order = sorted((n for n in scripts if re.match(r"test($|[:_-])", n)), key=lambda n: (n != "test", "unit" not in n, n))
            found = [r for r in (self._complete(js_runner.parse_test_command(f"npm run {shlex.quote(n)}", scripts), directory) for n in order) if r]
            known = js_source.Resolver(self.workspace_dir, directory).dependencies
            usual = (("vitest", "vitest run"), ("jest", "jest"), ("mocha", "mocha"), ("@angular/cli", "ng test"), (_BROWSER_TESTS, "playwright test"))
            found += [r for r in (self._complete(js_runner.parse_test_command(c), directory) for name, c in usual if name in known) if r]
            # Tests that need no server and no browser come first.
            runner = min(found, key=lambda r: r.kind == js_runner.PLAYWRIGHT, default=None)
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
            return RepoSetupPlan(install, "", manager, "unknown", f"{reason}; supported are {_SUPPORTED}.")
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
        """Existing tests of the runner in use: a project often has Playwright tests beside its unit tests."""
        browser = self.runner is not None and self.runner.kind == js_runner.PLAYWRIGHT
        inside = f"{self.directory}/" if self.directory else ""
        for path in js_source.source_files(self.workspace_dir):
            if path.startswith(inside) and path.endswith(js_source.SCRIPT_EXTENSIONS) and js_source.is_test_path(path) and not js_source.is_test_setup(path):
                named = _AFFIX.match(path.rsplit("/", 1)[-1])
                text = js_source.read_text(self.workspace_dir, path) or ""
                if (_BROWSER_TESTS in text) != browser:
                    continue
                if (named and (named.group("prefix") or named.group("suffix"))) or js_source.read_source(path, text).test_names:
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
        # Angular and Playwright look for .spec files, and Angular only for TypeScript.
        kind = self.runner.kind if self.runner else ""
        usual = everywhere.most_common(1)[0][0] if everywhere else (
            ("", ".spec", "ts") if kind in (js_runner.ANGULAR, js_runner.KARMA) else ("", ".spec", "js") if kind == js_runner.PLAYWRIGHT else ("", ".test", "js"))
        folder = re.search(r"testDir:\s*[\"'](?:\./)?([\w./-]+)", self._playwright_config(self.directory)) if kind == js_runner.PLAYWRIGHT else None
        fallback = ([folder.group(1)] if folder else []) + (["src/app"] if kind in (js_runner.ANGULAR, js_runner.KARMA) else []) + list(_FALLBACK_DIRS)

        places = sorted(styles, key=lambda d: (-sum(styles[d].values()), d))
        places += [d for d in (posixpath.normpath(posixpath.join(self.directory, f)) for f in fallback)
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

    def check_test_relevance(self, test_code: str, workspace_dir: str, issue_text: str,
                             repo_symbols: Optional[Set[str]], test_path: str) -> Optional[str]:
        source = js_source.read_source(test_path, test_code)
        browser = self.runner is not None and self.runner.kind == js_runner.PLAYWRIGHT
        playwright = any(i.source == _BROWSER_TESTS for i in source.imports)
        # A Playwright project can wrap `test` in a file of its own.
        if self.runner is not None and (playwright != browser) and not (browser and any(i.source.startswith(".") for i in source.imports)):
            return (f"the project's tests run with Playwright, and the test does not import {_BROWSER_TESTS}" if browser else
                    f"the test is a Playwright test, and the project's tests run with {self.runner.kind}: set test.command to 'npx playwright test'")
        if browser:  # it sees the page, not the code, so no name in the code can be asked for
            return None if _OPENS_PAGE.search(test_code) else "the test does not open a page of the project with page.goto(...)"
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
        if (source.called | set(_USES_CLASS.findall(test_code))) & {name for i, found in local if found for name in i.names}:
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

    def is_tooling(self, path: str) -> bool:
        return bool(re.search(r"(^|/)(\.[^/]+|[^/]+\.config|gulpfile|gruntfile)\.[cm]?[jt]s$", path, re.IGNORECASE))

    def definition_pattern(self, name: str) -> str:
        return rf"^\s*(export\s+)?(default\s+)?(declare\s+)?(abstract\s+)?(async\s+)?(function\s*\*?|class|const|let|var|interface|type|enum)\s+{re.escape(name)}\b"

    def module_files(self, name: str, paths: Iterable[str]) -> List[str]:
        want = re.sub(r"^(\.{1,2}/|[@~]/)+|\.[cm]?[jt]sx?$|\.vue$|\.svelte$", "", name)
        return [p for p in paths if f"/{re.sub(r'(/index)?[.][a-z]+$', '', p)}".endswith(f"/{want}")]

    def referenced_files(self, text: str, workspace_dir: str) -> List[str]:
        """Paths as the issue or a stack trace writes them; '@scope/pkg.js' and URLs do not name repository files."""
        found = []
        for match in re.finditer(r"(?:/workspace/)?((?:[\w@.()\[\]-]+/)*[\w@.\[\]-]+\.(?:[cm]?[jt]sx?|vue|svelte|html?|s?css|sass|less))\b", text):
            path = re.sub(r"^(\.{1,2}/)+", "", match.group(1).lstrip("("))
            if "node_modules" not in path.split("/") and path not in found:
                found.append(path)
        return found

    def stack_traces(self, text: str) -> List[str]:
        return re.findall(r"(?m)^.*(?:Error|Exception)\b.*(?:\n\s+at .+)+", text)

    def package_manager(self, workspace_dir: str) -> str:
        return self._install()[1]
