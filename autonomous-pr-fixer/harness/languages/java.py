"""Java projects: Maven or Gradle, with JUnit or TestNG.

The reproduction test lies among the project's tests as CerberusReproduceTest.java. Its class keeps the author's name:
java_runner.py builds a copy of the workspace in which the file is called what the class needs, and where a file of the
project with that name gives way to it. The build tool, its directory and the source directories are read once from the
base commit, so a patch cannot change how it is judged.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, List, Optional, Set, Tuple

from harness.junit import ERROR, FAILED, PASSED, SKIPPED, JUnitReportError, TestCaseResult, TestReport
from harness.languages import java_source
from harness.languages.base import RepoSetupPlan
from harness.languages.source import read_text
from harness.languages.source_pack import SourcePack

REPRO_FILE = "CerberusReproduceTest.java"
_HARNESS_DIR = ".cerberus"
_RUNNER = f"{_HARNESS_DIR}/java_run.py"
_INIT = f"{_HARNESS_DIR}/java.gradle"
_PROJECT_DEPTH = 2
_MAX_SETUP_TESTS = 40
_GRADLE_BUILDS = ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")

#: Style and licence checks bound to phases before `test`. They judge how code looks, and the reproduction test has no licence header.
_MAVEN_OPTIONS = ("-B", "-ntp", "-Dstyle.color=never", "-DtrimStackTrace=false", "-Dcheckstyle.skip=true", "-Drat.skip=true", "-Dspotless.check.skip=true",
                  "-Dpmd.skip=true", "-Dcpd.skip=true", "-Dspotbugs.skip=true", "-Dlicense.skip=true", "-Dformatter.skip=true", "-Dimpsort.skip=true")
_IGNORE_NO_TESTS = ("-DfailIfNoTests=false", "-Dsurefire.failIfNoSpecifiedTests=false")
_GRADLE_OPTIONS = ("--no-daemon", "--console=plain", "--continue", "-Dorg.gradle.caching=false", "-Dorg.gradle.configuration-cache=false",
                   "-Dorg.gradle.unsafe.configuration-cache=false")
#: A failing test does not stop the build, so its exit code tells a broken build apart.
_GRADLE_INIT = """allprojects {
    tasks.withType(Test).configureEach {
        outputs.upToDateWhen { false }
        filter.failOnNoMatchingTests = false
        reports.html.required = false
    }
}
gradle.taskGraph.whenReady { graph -> graph.allTasks.findAll { it instanceof Test }.each { it.ignoreFailures = true } }
"""

_FRAME = re.compile(r"^\s*at\s+(?:[\w.@$-]*/{1,2})?(?P<cls>[\w.$]+)\.(?P<method>[\w$<>]+)\((?P<file>[^:)]*)(?::\d+)?\)", re.MULTILINE)
_LIBRARY = re.compile(r"^(java|javax|jdk|sun|com\.sun|org\.junit|junit|org\.testng|org\.hamcrest|org\.assertj|org\.mockito|org\.opentest4j|"
                      r"com\.google\.common\.truth|org\.apache\.maven\.surefire|org\.gradle|worker\.org\.gradle|kotlin\.test)\.")
_MISSING_CLASS = re.compile(r"\b(NoClassDefFoundError|ClassNotFoundException|NoSuchMethodError|NoSuchFieldError)\b")


@dataclass
class Build:
    tool: str                                       # maven or gradle
    directory: str = ""
    program: str = "mvn"
    goals: List[str] = field(default_factory=list)
    options: List[str] = field(default_factory=list)

    def __str__(self) -> str:
        return (f"cd {shlex.quote(self.directory)} && " if self.directory else "") + shlex.join([self.program, *self.goals, *self.options])


def _relative(path: str, directory: str) -> str:
    return posixpath.relpath(path or ".", directory or ".")


class JavaPack(SourcePack):
    name = "java"
    label = "Java"
    extensions = (".java",)
    image = "cerberus-sandbox:java21"
    dockerfile = "java.Dockerfile"
    fence = "java"
    report_suffix = ".json"
    forbidden_failures = frozenset({"NoClassDefFoundError", "ClassNotFoundException", "NoSuchMethodError", "NoSuchFieldError", "AbstractMethodError",
                                    "IncompatibleClassChangeError", "UnsupportedClassVersionError", "VerifyError", "InvalidTestClassError"})
    assertion_failures = frozenset({"AssertionError", "AssertionFailedError", "ComparisonFailure", "ArrayComparisonFailure", "MultipleFailuresError",
                                    "AssertJMultipleFailuresError", "SoftAssertionError", "MultipleFailureException", "AssertionErrorWithFacts",
                                    "ComparisonFailureWithFacts",
                                    # Mockito's verify()
                                    "WantedButNotInvoked", "ArgumentsAreDifferent", "TooManyActualInvocations", "TooFewActualInvocations",
                                    "NeverWantedButInvoked", "NoInteractionsWanted", "VerificationInOrderFailure"})
    manifests = ("pom.xml", *_GRADLE_BUILDS)
    build_files = ("pom.xml", "*.gradle", "*.gradle.kts", "gradle.properties", "gradle-wrapper.properties", "gradle-wrapper.jar", "gradlew", "gradlew.bat",
                   "libs.versions.toml", "mvnw", "mvnw.cmd", "maven-wrapper.properties", "maven.config", "jvm.config", "extensions.xml")
    skip_dirs = frozenset({"node_modules"})  # `build` and `target` can be packages; is_generated knows build output
    snippets = {"java": "ReproduceTest.java"}
    snippet_test = re.compile(r"^[ \t]*@(?:\w+\.)*(?:Test|ParameterizedTest|RepeatedTest|TestFactory|Theory)\b|^[ \t]*public[ \t]+void[ \t]+test\w*[ \t]*\(", re.MULTILINE)
    snippet_help = ("For a Java project, use a ```` ```java ```` block with a whole test class instead: its `package` line, its imports and at least one "
                    "`@Test` method. It runs with the project's Maven or Gradle build, among the existing tests of that package.")
    example_source = "src/main/java/org/example/Parser.java"
    example_test = "src/test/java/org/example/ParserTest.java"
    scratch_suffixes = (".java",)

    is_test_path = staticmethod(java_source.is_test_path)
    is_test_setup = staticmethod(java_source.is_test_setup)
    is_generated = staticmethod(java_source.is_generated)
    read_source = staticmethod(java_source.read_source)

    def __init__(self, workspace_dir: str, test_command: Optional[str] = None):
        super().__init__(workspace_dir, test_command)
        files = list(self.source_files(workspace_dir))
        self.roots = java_source.SourceRoots(workspace_dir, files)
        self.build = self._project(test_command)
        self.tests = [f for f in files if self.is_test_path(f)]

    # The project

    def _has(self, directory: str, *names: str) -> bool:
        return any(os.path.isfile(os.path.join(self.workspace_dir, directory, n)) for n in names)

    def _directories(self) -> Iterator[str]:
        level = [""]
        for _ in range(_PROJECT_DEPTH + 1):
            below = []
            for directory in level:
                yield directory
                below += sorted(posixpath.join(directory, e.name) for e in os.scandir(os.path.join(self.workspace_dir, directory))
                                if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name not in ("node_modules", "src"))
            level = below

    def _gradle(self, directory: str) -> str:
        """The wrapper, because a build works with the Gradle versions it was written for; else the installed one."""
        return "./gradlew" if self._has(directory, "gradlew") and self._has(directory, "gradle/wrapper/gradle-wrapper.jar") else "gradle"

    def _parse(self, command: str) -> Optional[Build]:
        """`mvn` or `gradle` with their goals and options, optionally after `cd DIR &&`. Anything else is not understood."""
        inside = re.match(r"\s*cd\s+([\w@./-]+)\s*&&\s*", command)
        directory = posixpath.normpath(inside.group(1)) if inside else ""
        directory = "" if directory == "." else directory
        try:
            words = shlex.split(command[inside.end():] if inside else command)
        except ValueError:
            return None
        if not words or directory.startswith(("..", "/")) or any(re.search(r"[;&|<>`$\n]", w) for w in words):
            return None
        tool = {"mvn": "maven", "mvnw": "maven", "gradle": "gradle", "gradlew": "gradle"}.get(words[0].rsplit("/", 1)[-1])
        if tool is None:
            return None
        goals, options, value = [], [], False
        for word in words[1:]:
            if value or word.startswith("-"):
                value = not value and word in ("-P", "-pl", "-f", "-s", "-x", "-p", "-T", "--projects", "--file", "--activate-profiles", "--exclude-task")
                options.append(word)
            elif word != "clean":
                goals.append(word)
        return Build(tool, directory, "mvn" if tool == "maven" else self._gradle(directory), goals or ["test"], options)

    def _project(self, test_command: Optional[str]) -> Optional[Build]:
        if test_command:
            return self._parse(test_command)
        for directory in self._directories():
            if self._has(directory, "pom.xml"):
                return Build("maven", directory, "mvn", ["test"])
            if self._has(directory, *_GRADLE_BUILDS):
                return Build("gradle", directory, self._gradle(directory), ["test"])
        return None

    def _module(self, path: str) -> str:
        """The nearest directory above a file with a build file; the project's directory if there is none."""
        assert self.build is not None
        names = ("pom.xml",) if self.build.tool == "maven" else ("build.gradle", "build.gradle.kts")
        directory = posixpath.dirname(path)
        while directory and directory != self.build.directory:
            if self._has(directory, *names):
                return directory
            directory = posixpath.dirname(directory)
        return self.build.directory

    def _setup_tests(self) -> List[str]:
        """One small test class per module. Maven downloads what runs the tests only when it runs one."""
        smallest: Dict[str, Tuple[int, str]] = {}
        inside = f"{self.build.directory}/" if self.build and self.build.directory else ""
        for path in self.tests:
            if not path.startswith(inside) or not re.search(r"(/Test\w*|Tests?|TestCase)\.java$", path):
                continue
            size = os.path.getsize(os.path.join(self.workspace_dir, *path.split("/")))
            module = self._module(path)
            if module in smallest and smallest[module][0] <= size:
                continue
            text = read_text(self.workspace_dir, path) or ""
            source = self.read_source(path, text)
            name = java_source.main_type(source, text)
            if source.test_names and name == self.module_name(path) and not re.search(rf"\babstract\s+class\s+{name}\b", text):
                smallest[module] = (size, ".".join(filter(None, (java_source.package_of(text), name))))
        return [name for _, (_, name) in sorted(smallest.items())][:_MAX_SETUP_TESTS]

    def setup_plan(self, sandbox: Any) -> RepoSetupPlan:
        build = self.build
        if build is None:
            reason = "The test command is not a single mvn or gradle command" if self.test_command else "No pom.xml or build.gradle was found"
            return RepoSetupPlan([], "", "unknown", "unknown", f"{reason}; supported are Maven and Gradle.")
        tests = self._setup_tests()
        where = f"cd {shlex.quote(build.directory)} && " if build.directory else ""
        if build.tool == "maven":
            command = [build.program, *build.goals, *build.options, *_MAVEN_OPTIONS, *_IGNORE_NO_TESTS, "-Dmaven.test.failure.ignore=true"]
            command += [f"-Dtest={','.join(tests)}"] if tests else []
        else:
            if sandbox is not None:
                sandbox.ensure_harness_dir()
                sandbox.write_file(_INIT, _GRADLE_INIT)
            command = [build.program, "-I", _relative(_INIT, build.directory), *build.goals, *build.options, *_GRADLE_OPTIONS]
            command += [word for name in tests for word in ("--tests", name)] if build.goals == ["test"] else []
        return RepoSetupPlan([where + shlex.join(command)], str(build), build.tool, "junit",
                             f"Detected {build.tool.capitalize()}" + (f" in {build.directory}/" if build.directory else "") + ".")

    def package_manager(self, workspace_dir: str) -> str:
        return self.build.tool if self.build else "unknown"

    def excluded_paths(self) -> List[str]:
        return ["target/", ".gradle/", "/build/", "**/build/classes/", "**/build/test-results/", "**/build/reports/", "**/build/tmp/", "**/build/libs/",
                "**/build/generated/", "**/build/resources/", "**/build/kotlin/", f"*{REPRO_FILE}"]

    # Running tests

    def _command(self, sandbox: Any, build: Build, report_path: str, test_path: Optional[str] = None) -> str:
        sandbox.ensure_harness_dir()
        with open(os.path.join(os.path.dirname(__file__), "java_runner.py"), encoding="utf-8") as f:
            sandbox.write_file(_RUNNER, f.read())
        runner = ["python3", _RUNNER, "--report", report_path]
        reproduction = getattr(sandbox, "reproduction_test_path", None)
        if reproduction:
            runner += ["--reproduction", reproduction]
        directory, selected = build.directory, []
        if test_path is not None:
            text = read_text(sandbox.workspace_dir, test_path)
            if text is None:
                raise ValueError(f"{test_path} cannot be read")
            classes = self._test_classes(test_path, text)
            if test_path == reproduction:
                runner += ["--as", posixpath.join(posixpath.dirname(test_path), f"{classes[0]}.java")]
            package = java_source.package_of(text)
            selected = [f"{package}.{c}" if package else c for c in classes]
        if build.tool == "maven":
            command = [build.program, "-o", *build.goals, *build.options, *_MAVEN_OPTIONS, *_IGNORE_NO_TESTS, "-Dmaven.test.failure.ignore=true"]
            if test_path is not None:
                module = _relative(self._module(test_path), build.directory)
                command += [f"-Dtest={','.join(selected)}", *(["-pl", module, "-am"] if module != "." else [])]
        else:
            if test_path is not None:
                directory = self._module(test_path)  # Gradle runs the tasks of the directory it is started in
            sandbox.write_file(_INIT, _GRADLE_INIT)
            program = build.program if build.program == "gradle" else _relative(posixpath.join(build.directory, "gradlew"), directory)
            program = program if "/" in program or program == "gradle" else f"./{program}"
            # The copy has no .cerberus/, so the script is named by where the command starts.
            command = [program, "--offline", "-I", "$CERBERUS_INIT", *build.goals, *build.options, *_GRADLE_OPTIONS]
            command += [word for name in selected for word in ("--tests", name)]
        runner += (["--directory", directory] if directory else []) + ["--", *command]
        line = shlex.join(runner)
        return line if build.tool == "maven" else line.replace("'$CERBERUS_INIT'", f'"$PWD/{_INIT}"')

    def _test_classes(self, test_path: str, text: str) -> List[str]:
        """The class the file is named after, then the file's other classes with tests."""
        source = self.read_source(test_path, text)
        first = java_source.main_type(source, text)
        if not first:
            raise ValueError(f"{test_path} declares no class")
        tests = set(source.test_names)
        others = [m.parent.split(".")[0] for m in source.definitions if m.parent and m.name in tests]
        return list(dict.fromkeys([first, *others]))

    def suite_command(self, sandbox: Any, test_command: str, report_path: str) -> Optional[Tuple[str, str]]:
        build = self._parse(test_command)
        return (self._command(sandbox, build, report_path), report_path) if build else None

    def reproduction_command(self, sandbox: Any, test_path: str, report_path: str) -> str:
        if self.build is None:
            raise ValueError(self.setup_plan(None).reason)
        return self._command(sandbox, self.build, report_path, test_path)

    def parse_report(self, sandbox: Any, data: bytes, exit_code: int) -> TestReport:
        try:
            found = json.loads(data)
            rows, crashed = found["cases"], bool(found["crashed"])
            cases = [self._case(sandbox.workspace_dir, row) for row in rows]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise JUnitReportError(f"The test report is not readable: {exc!r}") from exc
        # Parameters print differently in each run when their class has no toString(); one id then stands for all of them.
        worst: Dict[str, TestCaseResult] = {}
        rank = {SKIPPED: 0, PASSED: 1, FAILED: 2, ERROR: 3}
        for case in cases:
            before = worst.get(case.test_id)
            if before is None or rank[case.outcome] > rank[before.outcome]:
                worst[case.test_id] = case
        report = TestReport(list(worst.values()))
        if crashed or (exit_code != 0 and not report.ids_with(FAILED, ERROR)):
            report.cases.append(TestCaseResult("::build", ERROR, "the build or a test process ended with an error of its own"))
        return report

    def _case(self, workspace_dir: str, row: Dict[str, str]) -> TestCaseResult:
        name = re.sub(r"@[0-9a-f]{5,8}\b", "@…", row["name"])
        test_id = (f"{row['module']}:" if row["module"] else "") + f"{row['class']}::{name}"
        if row["outcome"] in ("passed", "skipped"):
            return TestCaseResult(test_id, PASSED if row["outcome"] == "passed" else SKIPPED, row.get("message", ""))
        details, message = row["details"], row["message"]
        exception = re.split(r"[.$]", row["type"] or "")[-1]
        missing = _MISSING_CLASS.search(details)
        if exception == "ExceptionInInitializerError" and missing:
            exception = missing.group(1)
        own = details.split("\nCaused by:", 1)[0]
        frames = [(m.group("cls"), re.sub(r"^lambda\$(.+)\$\d+$", r"\1", m.group("method")), m.group("file")) for m in _FRAME.finditer(own)]
        if not frames:
            frames = [(m.group("cls"), m.group("method"), m.group("file")) for m in _FRAME.finditer(details)]
        innermost = next((f for f in frames if not _LIBRARY.match(f[0])), None)
        location = (self._class_file(innermost[0]) or f"/{innermost[0]}") if innermost else None
        outcome = FAILED if self._in_test_body(workspace_dir, name, frames, exception, location) else ERROR
        if name in ("initializationError", "classMethod", "executionError") or message.startswith(("No tests found in", "No runnable methods")):
            outcome = ERROR
        return TestCaseResult(test_id, outcome, message, exception or None, location, details[-4000:])

    #: Path and full class names of the reproduction test, whose file is not named after its class.
    _reproduction: Optional[str] = None
    _reproduction_classes: Tuple[str, ...] = ()

    def _class_file(self, name: str) -> Optional[str]:
        """The reproduction test comes first: it stood in for the project's class of the same name. It is away while the suite runs."""
        if self._reproduction and any(name == c or name.startswith(f"{c}$") for c in self._reproduction_classes) and self.roots.is_file(self._reproduction):
            return self._reproduction
        return self.roots.class_file(name)

    def location_kind(self, location: Optional[str], workspace_dir: str, test_path: str) -> str:
        kind = super().location_kind(location, workspace_dir, test_path)
        return "test" if kind == "repo" and self.is_test_path(location or "") else kind  # a test helper is no repository code

    def _in_test_body(self, workspace_dir: str, name: str, frames: List[Tuple[str, str, str]], exception: str, location: Optional[str]) -> bool:
        """Whether a test itself failed, not what prepares or cleans up after it: the stack passes through a test method."""
        method = re.match(r"\w+", name)
        if method and any(method.group(0) == m for _, m, _ in frames):
            return True
        tests: Dict[str, Set[str]] = {}
        in_test_file = False
        for cls, called, _ in frames:
            if _LIBRARY.match(cls):
                continue
            path = self._class_file(cls)
            if not path or not self.is_test_path(path):
                continue
            in_test_file = True
            if path not in tests:
                tests[path] = set(self.read_source(path, read_text(workspace_dir, path) or "").test_names)
            if called in tests[path]:
                return True
        # `@Test(expected = ...)` and errors on another thread leave no trace of the test.
        return not in_test_file and (exception in self.assertion_failures or bool(location and not location.startswith("/")))

    # The reproduction test

    def reproduction_path(self, workspace_dir: str, test_code: str, hint: str = "") -> str:
        """Among the tests of its package, in the module whose classes it uses."""
        source = self.read_source(REPRO_FILE, test_code)
        package = java_source.package_of(test_code).replace(".", "/")
        hint = posixpath.normpath(hint.replace("\\", "/"))
        roots = [r for r in self.roots.files if self.is_test_path(posixpath.join(r, "X.java"))]
        used: Dict[str, int] = defaultdict(int)
        for root in roots:
            module = root.split("/src/")[0] if "/src/" in root else "" if root.startswith("src/") else posixpath.dirname(root)
            for item in source.imports:
                found = self.roots.class_file(item.source, posixpath.join(root, "X.java"))
                used[root] += bool(found and not self.is_test_path(found) and (not module or found.startswith(f"{module}/")))
        roots.sort(key=lambda r: (not hint.startswith(f"{r}/"), not os.path.isdir(os.path.join(workspace_dir, r, package)), -used[r], -self.roots.files[r], r))
        if not roots:
            base = self.build.directory if self.build else ""
            roots = [posixpath.join(base, "src/test/java")]
        path = posixpath.join(roots[0], package, REPRO_FILE)
        self._reproduction = path
        prefix = f"{package.replace('/', '.')}." if package else ""
        self._reproduction_classes = tuple(prefix + d.name for d in source.definitions if d.parent is None and d.kind in ("class", "type"))
        return path

    def syntax_error(self, test_code: str, test_path: str) -> Optional[str]:
        source = self.read_source(test_path, test_code)
        return None if java_source.main_type(source, test_code) else "the test declares no class"

    def check_test_relevance(self, test_code: str, workspace_dir: str, issue_text: str,
                             repo_symbols: Optional[Set[str]], test_path: str) -> Optional[str]:
        files = [f for i in self.read_source(test_path, test_code).imports for f in self.resolve(i.source, test_path)]
        if not any(not self.is_test_path(f) for f in files):
            return "the test does not use any class of the repository"
        # A file the issue points to is no name the test has to use.
        return super().check_test_relevance(test_code, workspace_dir, re.sub(r"[\w./-]+\.java\b", " ", issue_text), repo_symbols, test_path)

    def resolve(self, source: str, importer: str) -> List[str]:
        if source.endswith(".*"):
            package = source[:-2]
            return self.roots.package_files(package) or [f for f in [self.roots.class_file(package, importer)] if f]
        found = self.roots.class_file(source, importer)
        return [found] if found else []

    # Source code

    def definition_pattern(self, name: str) -> str:
        modifiers = r"(?:(?:public|protected|private|static|final|abstract|default|synchronized|native|sealed|non-sealed|strictfp)\s+)*"
        return (rf"^\s*(?!return\b|new\b|throw\b|else\b|assert\b|case\b)(?:@[\w.]+(?:\([^)]*\))?\s+)*{modifiers}"
                rf"(?:(?:class|interface|enum|record|@interface)\s+{re.escape(name)}\b|(?:<[^(]*>\s+)?[\w.]+(?:<[^(]*>)?(?:\[\])*\s+{re.escape(name)}\s*\("
                rf"|{re.escape(name)}\s*\([^;]*\{{\s*$)")

    def module_files(self, name: str, paths: Iterable[str]) -> List[str]:
        want = re.sub(r"\.java$", "", name).replace(".", "/")
        return [p for p in paths if f"/{p[:-len('.java')]}".endswith(f"/{want}")]

    def referenced_files(self, text: str, workspace_dir: str) -> List[str]:
        """Paths, and the files that stack frames and full class names stand for."""
        found = [f for f in super().referenced_files(text, workspace_dir) if "/" in f]
        for name in re.findall(r"\b(?:[a-z_][\w]*\.)+[A-Z][\w$]*", text):
            path = None if _LIBRARY.match(name) else self.roots.class_file(name)
            if path and path not in found:
                found.append(path)
        named = {posixpath.basename(f) for f in found}
        for name in dict.fromkeys(re.findall(r"(?<![\w/.])([A-Z]\w*\.java)\b", text)):
            here = [f for f in self.source_files(workspace_dir) if posixpath.basename(f) == name] if name not in named else []
            found += here if len(here) == 1 else []
        return found

    def stack_traces(self, text: str) -> List[str]:
        return re.findall(r"(?m)^.*(?:Exception|Error)\b.*(?:\n\s+at .+|\n\s*\.\.\. \d+ (?:more|common frames omitted)|\nCaused by: .*)+", text)
