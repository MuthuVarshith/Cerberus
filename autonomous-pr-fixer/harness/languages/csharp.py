"""C# projects: SDK-style projects, tested with xUnit, NUnit or MSTest through `dotnet`.

A project file compiles every .cs file below it, so the reproduction test goes into a test project's directory. The
project's own test file, as it is after a fix, is often the reproduction test, and then the old version of that file
declares the same classes. While the reproduction runs, such twins are left out of the build by a targets file that
Cerberus passes to MSBuild; no file of the repository changes. New test files of a patch are left out in the same way.

Which test projects there are, and which target framework of each runs in the sandbox, is settled before the patch.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple
from xml.sax.saxutils import escape, quoteattr

from harness.docker_sandbox import HARNESS_DIR
from harness.junit import ERROR, FAILED, MAX_REPORT_BYTES, PASSED, SKIPPED, JUnitReportError, TestCaseResult, TestReport
from harness.languages import csharp_source
from harness.languages.base import RepoSetupPlan
from harness.languages.source import read_text, walk_files
from harness.languages.source_pack import SourcePack

HELPER = f"{HARNESS_DIR}/dotnet_tests.py"
TARGETS = f"{HARNESS_DIR}/reproduction.targets"
REPRO_FILE = "CerberusReproduceTests.cs"

_FRAMEWORKS = {"xunit": r"\bXunit\b|\[(Fact|Theory)\b", "nunit": r"\bNUnit\b|\[(Test|TestCase|TestFixture)\b",
               "mstest": r"VisualStudio\.TestTools|\[(TestMethod|TestClass)\b", "tunit": r"\bTUnit\b"}
#: Projects with "test" in their name that are no test suite.
_NO_SUITE = re.compile(r"(^|/)(samples?|examples?|templates?|bench(marks?)?|perf)/|benchmark|performancetests", re.IGNORECASE)
#: Code in a test project that runs before, or changes, tests which do not mention it. What conftest.py is to pytest.
_HOOKS = re.compile(r"\[\s*(?:assembly|module)\s*:|\b(ModuleInitializer|SetUpFixture|AssemblyInitialize|AssemblyCleanup|GlobalTestInitialize|ITestAction"
                    r"|Before(?=\s*\(\s*(?:Assembly|TestSession|TestDiscovery))|BeforeEvery)\b")

# The runners print the exception's type in front of every message but that of their own assertions.
_TYPED = re.compile(r"\s*(?:Test method \S+ threw exception:\s*)?((?:[A-Za-z_][\w`]*[.+])*[A-Za-z_][\w`]*)(?:<[^>\n]*>)?\s?: ")
_NAMED_LIKE_ERROR = re.compile(r"[.+]|(Exception|Error|Failure)$")
_BROKEN_FIXTURE = re.compile(r"\s*(OneTimeSetUp: |Class Initialization method|Initialization method|Assembly Initialization method"
                             r"|The following constructor parameters|(Class|Collection|Assembly) fixture type|A test class may only define|No suitable constructor"
                             r"|Unable to create instance of class|Unable to (get|set) \S*TestContext|Cannot (create an instance of|run test method)"
                             r"|Method \S+ (does not exist|has wrong signature)|Wrong number of arguments|No arguments were provided|Catastrophic failure"
                             r"|System\.InvalidOperationException : (No data found|The test method|Test data))", re.IGNORECASE)
_AROUND = re.compile(r"\s*(SetUp|TearDown|OneTimeTearDown) : ")
_TIMEOUT = re.compile(r"\s*(Test execution timed out|Test exceeded (the )?Timeout|Test '?\S+'? (exceeded|timed out)|Test timed out)", re.IGNORECASE)
_FRAME = re.compile(r"^\s*at .+? in (.+?):(?:line )?\d+\s*$", re.MULTILINE)
_CANNOT_LINK = {"MissingMethodException": "Method not found", "MissingFieldException": "Field not found", "MissingMemberException": "Member not found"}

_OPTIONS = {"-f": "framework", "--framework": "framework", "-c": "configuration", "--configuration": "configuration", "--filter": "filter",
            "-s": "settings", "--settings": "settings"}
_IGNORED = {"--no-build": 0, "--no-restore": 0, "--nologo": 0, "-v": 1, "--verbosity": 1, "-l": 1, "--logger": 1, "--results-directory": 1,
            "--collect": 1, "--blame": 0, "--project": 0, "--solution": 0}


@dataclass
class TestCommand:
    """`dotnet test`, understood. Without projects it means all test projects."""
    projects: List[str] = field(default_factory=list)
    framework: str = ""
    configuration: str = ""
    filter: str = ""
    settings: str = ""
    properties: List[str] = field(default_factory=list)

    def __str__(self) -> str:
        options = [o for name, value in (("-f", self.framework), ("-c", self.configuration), ("--filter", self.filter), ("--settings", self.settings))
                   if value for o in (name, value)] + self.properties
        return " && ".join(shlex.join(["dotnet", "test", p, *options]) for p in self.projects)

    @property
    def build_options(self) -> List[str]:
        return ([f"-p:Configuration={self.configuration}"] if self.configuration else []) + self.properties


@dataclass
class ProjectFile:
    path: str
    text: str
    sdk_style: bool
    is_test: bool

    @property
    def directory(self) -> str:
        return posixpath.dirname(self.path)

    @property
    def framework(self) -> str:
        names = " ".join(re.findall(r'(?:Include|Update|Sdk)\s*=\s*"([^"]+)"', self.text)).lower()
        return next((f for f in ("nunit", "xunit", "mstest", "tunit") if f in names), "")


def _escape(path: str) -> str:
    """A path as MSBuild wants it: these characters mean something else there."""
    return re.sub(r"[%*?@$();']", lambda m: f"%{ord(m.group()):02X}", path)


def _tokens(command: str) -> Optional[List[str]]:
    try:
        return shlex.split(command)
    except ValueError:
        return None


class CSharpPack(SourcePack):
    name = "csharp"
    label = "C#"
    extensions = csharp_source.EXTENSIONS
    image = "cerberus-sandbox:dotnet10"
    dockerfile = "dotnet.Dockerfile"
    fence = "csharp"
    report_suffix = ".json"
    # Named as the report reader below names them: what the runtime says when a test was built against other code.
    forbidden_failures = frozenset({"MissingMethodException (method not found)", "MissingFieldException (field not found)",
                                    "MissingMemberException (member not found)", "TypeLoadException", "AssemblyLoadException", "BadImageFormatException",
                                    "EntryPointNotFoundException", "DllNotFoundException"})
    # Mock libraries raise their own types for a call that was expected and did not happen.
    assertion_failures = frozenset({"AssertionException", "MultipleAssertException", "AssertFailedException", "AssertionFailedException",
                                    "ShouldAssertException", "MockException", "ReceivedCallsException", "ExpectationException", "VerifyException"})
    manifests = ("*.sln", "*.slnx", "*.csproj")
    build_files = ("*.sln", "*.slnx", "*.csproj", "*.props", "*.targets", "packages.lock.json", "global.json", "nuget.config", "NuGet.config", "NuGet.Config",
                   "*.csproj.user", "Directory.Build.rsp", "MSBuild.rsp", "*.projitems")
    skip_dirs = csharp_source.SKIP_DIRS
    snippets = {"csharp": "ReproduceTests.cs", "cs": "ReproduceTests.cs", "c#": "ReproduceTests.cs"}
    snippet_test = re.compile(rf"^[ \t]*\[[^\]\n]*\b(?:{'|'.join(sorted(csharp_source.TEST_ATTRIBUTES))})\b", re.MULTILINE)
    snippet_help = ("For a C# project, use a ```` ```csharp ```` block with a whole test file: its `using` lines and a class with a `[Fact]`, `[Test]` or "
                    "`[TestMethod]` method. It is compiled into the project's own test project and runs there.")
    example_source = "src/Example/Parser.cs"
    example_test = "tests/Example.Tests/ParserTests.cs"
    scratch_suffixes = (".cs", ".csx")

    is_test_path = staticmethod(csharp_source.is_test_path)
    is_test_setup = staticmethod(csharp_source.is_test_setup)
    is_generated = staticmethod(csharp_source.is_generated)
    read_source = staticmethod(csharp_source.read_source)

    def __init__(self, workspace_dir: str, test_command: Optional[str] = None):
        super().__init__(workspace_dir, test_command)
        self.projects = [self._read_project(p) for p in walk_files(workspace_dir, (".csproj",), self.skip_dirs)]
        self.command = self._parse(test_command) if test_command else TestCommand([p.path for p in self._suite()])
        self.base_files = self._test_files()
        self._hint = ""
        self._namespaces: Optional[csharp_source.Namespaces] = None
        self._states: Dict[str, Dict[str, Dict[str, Any]]] = {}

    @classmethod
    def is_project(cls, workspace_dir: str) -> bool:
        """In the root, or one directory down, where many repositories keep the solution."""
        with os.scandir(workspace_dir) as entries:
            below = [e.path for e in entries if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name not in cls.skip_dirs]
        return super().is_project(workspace_dir) or any(name.endswith((".sln", ".slnx", ".csproj")) for d in below for name in os.listdir(d))

    # The project

    def _read_project(self, path: str) -> ProjectFile:
        text = re.sub(r"<!--.*?-->", "", read_text(self.workspace_dir, path) or "", flags=re.DOTALL)
        stem = posixpath.basename(path).rsplit(".", 1)[0]
        said = re.search(r"<IsTestProject>\s*(true|false)", text, re.IGNORECASE)
        tests = said.group(1).lower() == "true" if said else (
            re.search(r"Microsoft\.NET\.Test\.Sdk|MSTest\.Sdk|xunit\.runner\.visualstudio|NUnit3TestAdapter|MSTest\.TestAdapter|\"xunit\.v3\"|\"TUnit\"", text, re.IGNORECASE) is not None
            or re.search(r"(^|[a-z0-9._])(Tests?|Specs?)$", stem) is not None)
        return ProjectFile(path, text, re.search(r"<Project[^>]*\bSdk\s*=|<Import[^>]*\bSdk\s*=|<Sdk\b", text) is not None, tests)

    def _suite(self) -> List[ProjectFile]:
        return [p for p in self.projects if p.is_test and p.sdk_style and not _NO_SUITE.search(p.path)]

    def _owner(self, path: str) -> Optional[ProjectFile]:
        """The project whose directory a file is in."""
        around = [p for p in self.projects if not p.directory or path.startswith(f"{p.directory}/")]
        return max(around, key=lambda p: (len(p.directory), p.is_test), default=None)

    def _parse(self, command: str) -> Optional[TestCommand]:
        """`dotnet test` commands joined with &&; None for anything whose results could not be read."""
        found: Optional[TestCommand] = None
        directory = ""
        for part in command.split("&&"):
            words = _tokens(part)
            if words and words[0] == "cd" and len(words) == 2 and found is None:
                directory = posixpath.normpath(posixpath.join(directory, words[1]))
                continue
            if not words or words[:2] != ["dotnet", "test"]:
                return None
            one = TestCommand()
            rest = iter(words[2:])
            for word in rest:
                name, equals, value = word.partition("=")
                if name in _OPTIONS:
                    setattr(one, _OPTIONS[name], value if equals else next(rest, ""))
                elif re.match(r"(-p|--property|/p)[:=]", word):
                    one.properties.append("-p:" + re.split(r"[:=]", word, maxsplit=1)[1])
                elif word in _IGNORED or name in _IGNORED or re.match(r"(-v|-l|--logger|--verbosity|/v)[:=]", word):
                    if word in _IGNORED and _IGNORED[word]:
                        next(rest, "")
                elif word.startswith("-"):
                    return None
                else:
                    named = self._named(posixpath.normpath(posixpath.join(directory, word.replace("\\", "/"))))
                    if not named:
                        return None
                    one.projects += named
            if not one.projects:
                one.projects = self._named(directory or ".")
            if not one.projects:
                return None
            if found is None:
                found = one
            elif (found.framework, found.build_options, found.filter, found.settings) != (one.framework, one.build_options, one.filter, one.settings):
                return None
            else:
                found.projects += [p for p in one.projects if p not in found.projects]
        return found

    def _named(self, path: str) -> List[str]:
        """The test projects that a project, a solution or a directory stands for."""
        suite = self._suite()
        if path.endswith((".sln", ".slnx")):
            text = (read_text(self.workspace_dir, path) or "").replace("\\", "/")
            listed = {posixpath.normpath(posixpath.join(posixpath.dirname(path), p)) for p in re.findall(r'"([^"\n]+\.csproj)"', text)}
            return [p.path for p in suite if p.path in listed]
        if path.endswith(".csproj"):
            return [p.path for p in self.projects if p.path == path]
        return [p.path for p in suite if path == "." or p.path.startswith(f"{path}/")]

    def package_manager(self, workspace_dir: str) -> str:
        return "nuget"

    def setup_plan(self, sandbox: Any) -> RepoSetupPlan:
        frameworks = sorted({p.framework for p in self.projects if self.command and p.path in self.command.projects and p.framework})
        if not self.command or not self.command.projects:
            if self.test_command:
                reason = f"The test command `{self.test_command}` is not a `dotnet test` command Cerberus can read."
            elif any(p.is_test for p in self.projects):
                reason = "The test projects have the old project format, which needs .NET Framework on Windows."
            else:
                reason = "No test project was found (a .csproj that uses xUnit, NUnit or MSTest)."
            return RepoSetupPlan([], "", "nuget", "unknown", reason)
        if hasattr(sandbox, "write_file"):
            self._write_helper(sandbox)
        setup = ["python3", "-I", HELPER, "setup", *self.command.projects, *self._shared_arguments()]
        # `dotnet --version` fails, and says which SDK global.json asks for, when the image has no SDK the project accepts.
        return RepoSetupPlan(["dotnet --version", shlex.join(setup)], str(self.command), "nuget", "/".join(frameworks) or "unknown",
                             f"Detected {len(self.command.projects)} .NET test project(s): {', '.join(self.command.projects[:5])}.")

    def excluded_paths(self) -> List[str]:
        return ["bin/", "obj/", "TestResults/", "[Cc]erberus[Rr]eproduce*"]

    # Running tests

    def _write_helper(self, sandbox: Any) -> None:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "csharp_tests.py"), encoding="utf-8") as f:
            sandbox.write_file(HELPER, f.read())

    def _shared_arguments(self, command: Optional[TestCommand] = None) -> List[str]:
        command = command or self.command or TestCommand()
        return ([f"--framework={command.framework}"] if command.framework else []) + [f"--option={o}" for o in command.build_options]

    def _state(self, sandbox: Any, command: TestCommand) -> Dict[str, Dict[str, Any]]:
        """Framework and way of testing of each project, asked once: the first question comes before any patch."""
        key = str(command)
        if key not in self._states:
            self._write_helper(sandbox)
            asked = sandbox.exec(shlex.join(["python3", "-I", HELPER, "state", *command.projects, *self._shared_arguments(command)]))
            try:
                self._states[key] = json.loads(asked.stdout.strip().splitlines()[-1])
            except (ValueError, IndexError):
                raise ValueError(f"The .NET projects could not be read: {(asked.stdout + asked.stderr)[-1500:]}") from None
        return self._states[key]

    def _run(self, sandbox: Any, command: TestCommand, projects: List[str], report_path: str, classes: Iterable[str] = (), targets: str = "") -> str:
        """Shell command that builds and tests `projects`. Those that did not even build before the patch are left out."""
        state = self._state(sandbox, command)
        usable = [p for p in projects if "error" not in state.get(p, {"error": ""})]
        if not usable:
            raise ValueError("; ".join(f"{p}: {state.get(p, {}).get('error', 'unknown project')}" for p in projects))
        self._write_helper(sandbox)
        words = ["python3", "-I", HELPER, "run", f"--report={report_path}"]
        for project in usable:
            words += [f"--project={project}", f"--framework={state[project]['framework']}", f"--engine={state[project]['engine']}"]
        words += [f"--class={c}" for c in classes] + [f"--option={o}" for o in command.build_options]
        words += [f"--targets={targets}"] if targets else []
        words += [f"--settings={command.settings}"] if command.settings else []
        words += [f"--filter={command.filter}"] if command.filter and not classes else []
        return shlex.join(words)

    def suite_command(self, sandbox: Any, test_command: str, report_path: str) -> Optional[Tuple[str, str]]:
        command = self._parse(test_command)
        if command is None or self._hook_changes():
            return None
        try:
            return self._run(sandbox, command, command.projects, report_path), report_path
        except ValueError:
            return None

    def reproduction_command(self, sandbox: Any, test_path: str, report_path: str) -> str:
        """Build the test's project and run the classes of that one file."""
        if self.command is None or not self.command.projects:
            raise ValueError(self.setup_plan(None).reason)
        owner = self._owner(test_path)
        if owner is None or not owner.sdk_style:
            raise ValueError(f"{test_path} is not in the directory of a test project")
        hooks = self._hook_changes()
        if hooks:
            raise ValueError(f"{hooks[0]} changes how the other tests run")
        code = read_text(self.workspace_dir, test_path) or ""
        types = csharp_source.read_file(code).types
        classes = [t.full_name for t in types if "+" not in t.name]
        if not classes:
            raise ValueError(f"{test_path} declares no class")
        placed = getattr(sandbox, "reproduction_test_path", None)
        left_out = self._left_out(owner, test_path, types) if test_path == placed else [placed] if placed else []
        root = "$([System.IO.Path]::GetFullPath($(MSBuildThisFileDirectory)..))/"
        items = [f"<Compile Remove={quoteattr(root + _escape(p))} />" for p in [*left_out, test_path]]
        items.append(f"<Compile Include={quoteattr(root + _escape(test_path))} />")  # also where the project lists its files one by one
        sandbox.write_file(TARGETS, "\n".join([
            "<Project>", f"  <PropertyGroup><CerberusTestProject>{escape(root + _escape(owner.path))}</CerberusTestProject></PropertyGroup>",
            "  <ItemGroup Condition=\"'$(MSBuildProjectFullPath)' == '$(CerberusTestProject)'\">", *(f"    {i}" for i in items), "  </ItemGroup>", "</Project>", ""]))
        command = self.command if owner.path in self.command.projects else TestCommand(
            [owner.path], self.command.framework, self.command.configuration, "", self.command.settings, self.command.properties)
        return self._run(sandbox, command, [owner.path], report_path, classes, TARGETS)

    def _test_files(self) -> Dict[str, int]:
        """Source files in the directories of test projects, with the number of hooks in each."""
        found = {}
        directories = [p.directory for p in self.projects if p.is_test]
        for path in walk_files(self.workspace_dir, self.extensions, self.skip_dirs):
            if any(not d or path.startswith(f"{d}/") for d in directories):
                found[path] = len(_HOOKS.findall(read_text(self.workspace_dir, path) or ""))
        return found

    def _hook_changes(self) -> List[str]:
        """Test files that got new code which runs around other tests. The reproduction test itself may have some."""
        placed = posixpath.basename(REPRO_FILE)
        return [p for p, hooks in self._test_files().items() if hooks > self.base_files.get(p, 0) and posixpath.basename(p) != placed]

    def _left_out(self, owner: ProjectFile, test_path: str, types: List[csharp_source.Type]) -> List[str]:
        """Files the project is built without: older versions of the reproduction test, and test files that are not in the base commit."""
        own = {t.full_name for t in types if not t.partial}
        found = []
        for path in self._test_files():
            if path == test_path or self._owner(path) is not owner:
                continue
            twin = path == self._hint or own & {t.full_name for t in csharp_source.read_file(read_text(self.workspace_dir, path) or "").types if not t.partial}
            if twin or path not in self.base_files:
                found.append(path)
        return found

    def parse_report(self, sandbox: Any, data: bytes, exit_code: int) -> TestReport:
        if len(data) > MAX_REPORT_BYTES:
            raise JUnitReportError(f"The test report exceeds {MAX_REPORT_BYTES} bytes.")
        try:
            rows = json.loads(data)["cases"]
            cases = [self._case(row) for row in rows]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise JUnitReportError(f"The test report is not readable: {exc!r}") from None
        # Rows of data can have the same name. Worst first, so that the same number of failures gets the same names.
        cases.sort(key=lambda c: (c.test_id, {ERROR: 0, FAILED: 1, SKIPPED: 2}.get(c.outcome, 3)))
        seen: Counter = Counter()
        for case in cases:
            seen[case.test_id] += 1
            if seen[case.test_id] > 1:
                case.test_id += f" #{seen[case.test_id]}"
        if exit_code and not any(c.outcome in (FAILED, ERROR) for c in cases):
            cases.append(TestCaseResult("::test run", ERROR, f"the test run ended with exit code {exit_code}"))
        return TestReport(cases)

    def _case(self, row: Dict[str, str]) -> TestCaseResult:
        owner, name = row["class"], row["name"]
        test_id = f"{row['project']}::{owner}::{name[len(owner) + 1:] if owner and name.startswith(owner + '.') else name}"
        outcome = {"Passed": PASSED, "Failed": FAILED, "NotExecuted": SKIPPED, "Inconclusive": SKIPPED}.get(row["outcome"], ERROR)
        message, stack = row["message"], row["stack"]
        if outcome in (PASSED, SKIPPED):
            return TestCaseResult(test_id, outcome, message[:500])
        exception, location = failure(message, stack)
        if exception is None and _BROKEN_FIXTURE.match(message):
            outcome = ERROR  # what a setup error is to pytest
        return TestCaseResult(test_id, outcome, message[:2000], exception, self._location(location), f"{message}\n{stack}"[-4000:])

    def _location(self, frames: List[str]) -> Optional[str]:
        """The innermost frame with a file of the repository. Frames of .NET itself and of most packages name no file."""
        for frame in frames:
            path = re.sub(r"^/_/|^/workspace/", "", frame.replace("\\", "/"))
            if not posixpath.isabs(path) and os.path.isfile(os.path.join(self.workspace_dir, path)):
                return path
        return frames[0] if frames else None

    # The reproduction test

    def reproduction_path(self, workspace_dir: str, test_code: str, hint: str = "") -> str:
        """In the test project the hint names, else the one that uses the same test framework and namespaces."""
        self._hint = posixpath.normpath(hint.replace("\\", "/")) if hint else ""
        directory = posixpath.dirname(self._hint)
        owner = self._owner(self._hint) if directory and os.path.isdir(os.path.join(workspace_dir, directory)) else None
        if owner is not None and owner.is_test:
            return posixpath.join(directory, REPRO_FILE)
        chosen = [p for p in self.projects if self.command and p.path in self.command.projects] or [p for p in self.projects if p.is_test]
        if not chosen:
            return f"tests/{REPRO_FILE}"
        framework = next((name for name, pattern in _FRAMEWORKS.items() if re.search(pattern, test_code)), "")
        wanted = csharp_source.read_file(test_code).source
        mine = {i.source for i in wanted.imports}

        def score(project: ProjectFile) -> Tuple[int, int, int]:
            files = [p for p in self.base_files if self._owner(p) is project]
            sources = [csharp_source.read_file(read_text(workspace_dir, p) or "").source for p in files]
            return (project.framework in ("", framework) or not framework, len(mine & {i.source for s in sources for i in s.imports}), len(files))

        return posixpath.join(max(chosen, key=score).directory, REPRO_FILE)

    # Source code

    def resolve(self, source: str, importer: str) -> List[str]:
        if self._namespaces is None or not self._namespaces.current(importer):
            self._namespaces = csharp_source.Namespaces(self.workspace_dir)
        return self._namespaces.uses(source, importer)

    def is_tooling(self, path: str) -> bool:
        return bool(_NO_SUITE.search(path)) or path.split("/")[0] in ("build", "eng", "tools")

    def definition_pattern(self, name: str) -> str:
        escaped = re.escape(name)
        return (rf"^\s*(\[[^\]]*\]\s*)*((public|private|protected|internal|static|sealed|abstract|partial|readonly|ref|file|unsafe|new|virtual|override|async|extern|required)\s+)*"
                rf"((class|struct|interface|enum|record(\s+(class|struct))?|delegate\s+[\w<>\[\],.?]+|namespace)\s+{escaped}\b"
                rf"|[\w<>\[\],.?()]+(\s*,\s*[\w<>\[\],.?]+)*\s+([\w.<>]+\.)?{escaped}\s*(<[^>]*>)?\s*(\(|\{{|=>|$)|{escaped}\s*\()")

    def module_files(self, name: str, paths: Iterable[str]) -> List[str]:
        """A namespace, a type with its namespace, or a file."""
        found = super().module_files(name, paths)
        if found or "." not in name:
            return found
        tail = name.rsplit(".", 1)[-1]
        return [p for p in paths if self.module_name(p) == tail]

    def stack_traces(self, text: str) -> List[str]:
        return re.findall(r"(?m)^.*(?:Exception|Error|Failure)\b.*(?:\n\s*(?:at |---).+)+", text)



def failure(message: str, stack: str) -> Tuple[Optional[str], List[str]]:
    """(exception type, files of the stack trace from the innermost frame) of a failed test."""
    frames = [m.group(1) for m in _FRAME.finditer(stack)]
    if _TIMEOUT.match(message) or "TestTimeoutException" in message[:200]:
        return "TestTimeoutException", frames
    if _BROKEN_FIXTURE.match(message):
        return None, frames
    message = _AROUND.sub("", message, count=1) if _AROUND.match(message) else message
    typed = _TYPED.match(message)
    if typed is None and message.lstrip().startswith("Test method "):  # MSTest puts the type on the next line, with a plain colon
        typed = re.match(r"\s*Test method .+? threw exception:\s*((?:\w+[.+])*\w+): ", message, re.DOTALL)
    if typed is None or not _NAMED_LIKE_ERROR.search(typed.group(1)):
        # An assertion of the test framework. Complaints of the runner itself have no stack trace.
        return ("AssertionException" if frames else None), frames
    full = typed.group(1)
    short = re.split(r"[.+]", full)[-1].split("`")[0]
    if full.startswith("Xunit.Sdk."):
        return "AssertionException", frames
    if short in _CANNOT_LINK and _CANNOT_LINK[short] in message:
        return f"{short} ({_CANNOT_LINK[short].lower()})", frames
    if short in ("FileNotFoundException", "FileLoadException") and "Could not load file or assembly" in message:
        return "AssemblyLoadException", frames
    return short, frames



