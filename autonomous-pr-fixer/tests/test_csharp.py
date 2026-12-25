"""The C# language pack, without running anything: reading projects, reports and sources."""
from __future__ import annotations

import json
import os
import re
from types import SimpleNamespace

import pytest

from github.issue_commands import extract_reproduction_test, reproduction_test_name, reproduction_test_problem
from harness.junit import ERROR, FAILED, PASSED, SKIPPED
from harness.languages import csharp_source, csharp_tests, detect_language
from harness.languages.csharp import CSharpPack, failure
from harness.scope_gate import is_test_path, is_test_setup
from tests import csharp_fixtures as fx

TESTS = "tests/Shop.Text.Tests/Shop.Text.Tests.csproj"


class FakeSandbox:
    """Answers the question about the projects; keeps what is written and run."""

    def __init__(self, pack, state=None, reproduction=None):
        self.workspace_dir, self.reproduction_test_path = pack.workspace_dir, reproduction
        self.state = state if state is not None else {p: {"framework": "net8.0", "engine": "vstest"} for p in pack.command.projects}
        self.files, self.commands = {}, []

    def write_file(self, path, text):
        self.files[path] = text

    def exec(self, command, **_):
        self.commands.append(command)
        return SimpleNamespace(stdout="Welcome\n" + json.dumps(self.state) + "\n", stderr="", exit_code=0)


def write(root, files):
    for path, text in files.items():
        full = os.path.join(str(root), path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)
    return str(root)


@pytest.fixture
def workspace(tmp_path):
    return write(tmp_path, fx.project().files)


def case(message="", stack="", outcome="Failed", name="Shop.Tests.A.Works", owner="Shop.Tests.A"):
    return {"class": owner, "name": name, "outcome": outcome, "message": message, "stack": stack, "project": "Shop.Tests"}


def report(pack, *cases, exit_code=1):
    return pack.parse_report(None, json.dumps({"cases": list(cases)}).encode(), exit_code).cases


# Projects

def test_the_solution_may_be_one_directory_down(tmp_path):
    assert detect_language(write(tmp_path / "a", {"Shop.sln": ""})) == "csharp"
    assert detect_language(write(tmp_path / "b", {"src/Shop.sln": "", "README.md": ""})) == "csharp"
    assert not CSharpPack.is_project(write(tmp_path / "c", {"docs/x/Shop.sln": ""}))


def test_only_suites_are_tested(tmp_path):
    test = fx.project().files[TESTS]
    pack = CSharpPack(write(tmp_path, {
        "src/Shop/Shop.csproj": '<Project Sdk="Microsoft.NET.Sdk" />', "tests/Shop.Tests/Shop.Tests.csproj": test, "samples/Web.Tests/Web.Tests.csproj": test,
        "tests/Shop.Benchmarks/Shop.Benchmarks.csproj": test, "tests/Helpers/Helpers.csproj": test.replace("<IsPackable>", "<IsTestProject>false</IsTestProject><IsPackable>"),
        "tests/Old.Tests/Old.Tests.csproj": '<Project ToolsVersion="12.0"><Reference Include="nunit.framework" /></Project>'}))
    assert str(pack.command) == "dotnet test tests/Shop.Tests/Shop.Tests.csproj"
    plan = pack.setup_plan(None)
    assert plan.install_commands[0] == "dotnet --version" and "setup tests/Shop.Tests/Shop.Tests.csproj" in plan.install_commands[1]
    assert (plan.package_manager, plan.test_framework) == ("nuget", "xunit")


@pytest.mark.parametrize("command, understood", [
    ("dotnet test", f"dotnet test {TESTS}"),
    ("dotnet test Shop.slnx -c Release --no-build --logger trx -v q", f"dotnet test {TESTS} -c Release"),
    ("cd tests/Shop.Text.Tests && dotnet test --framework net8.0 --filter Category=Fast", f"dotnet test {TESTS} -f net8.0 --filter Category=Fast"),
    (f"dotnet test {TESTS} -p:Fast=true", f"dotnet test {TESTS} -p:Fast=true"),
])
def test_a_test_command_is_understood(workspace, command, understood):
    assert str(CSharpPack(workspace, command).command) == understood


@pytest.mark.parametrize("command", ["make test", "dotnet test; true", "dotnet test nowhere", "dotnet test -- NUnit.Workers=1", "dotnet run --project tests",
                                     f"dotnet test {TESTS} -c Release && dotnet test {TESTS} -c Debug"])
def test_another_command_is_refused_with_a_reason(workspace, command):
    pack = CSharpPack(workspace, command)
    assert pack.setup_plan(None).test_command == "" and command in pack.setup_plan(None).reason
    assert pack.suite_command(FakeSandbox(CSharpPack(workspace)), command, "r.json") is None


def test_no_suite_gives_a_reason(tmp_path):
    assert "old project format" in CSharpPack(write(tmp_path / "a", {"Old.Tests.csproj": "<Project />"})).setup_plan(None).reason
    assert "No test project" in CSharpPack(write(tmp_path / "b", {"Shop.csproj": '<Project Sdk="Microsoft.NET.Sdk" />'})).setup_plan(None).reason


# Paths

@pytest.mark.parametrize("path, test", [
    ("tests/Shop.Text.Tests/Fixtures.cs", True), ("src/Shop.Tests/Data/Order.cs", True), ("Shop.UnitTests/A.cs", True), ("test/A.cs", True), ("src/Shop/ParserTests.cs", True),
    ("Shop.Specs/Cart.cs", True), ("tests/Shop.Tests/A.Works.verified.txt", True), ("src/Shop/Latest.cs", False), ("src/Contest/Entry.cs", False),
    ("src/Shop/Attestation.cs", False), ("src/TestAdapter.cs", False), ("src/Testing/Clock.cs", False)])
def test_test_paths(path, test):
    assert is_test_path(path) is test and csharp_source.is_test_path(path) is test


def test_files_of_other_languages_are_not_its_business():
    assert not csharp_source.is_test_path("tests/a.py") and not csharp_source.is_test_path("tests/readme.md")


def test_setup_and_generated_files():
    assert is_test_setup("tests/Shop.Tests/Shop.Tests.csproj") and is_test_setup("ci.runsettings") and is_test_setup("tests/Directory.Build.props")
    assert is_test_setup("tests/Shop.Tests/xunit.runner.json")
    assert not is_test_setup("src/Shop/Shop.csproj") and not is_test_setup("Directory.Build.props")
    assert CSharpPack.is_generated("src/Form.Designer.cs") and CSharpPack.is_generated("obj/x.g.cs") and not CSharpPack.is_generated("src/Designer.cs")
    assert CSharpPack.is_build_file("src/Shop/Shop.csproj") and CSharpPack.is_build_file("Directory.Packages.props") and CSharpPack.is_build_file("global.json")


# Sources

def test_definitions_calls_and_tests():
    source = csharp_source.read_source("a.cs", """
using static System.Math;
using Json = Shop.Text.JsonParser;
namespace Shop.Data {
  public partial class Cart<T> : Base where T : class {
    public Cart(int size) { }
    public int Count => 1;
    public int Total(int a, string b) { int Twice(int x) => x * 2; return Twice(a) + b.Trim().Length; }
    class Line { }
  }
  interface IStore { void Save(); }
  enum Kind { A }
  public class CartTests { [Fact] public void Adds() { new Cart<int>(1).Total(1, ""); } [Test, Explicit] public void B() { } void Help() { } }
}""")
    names = {(d.qualified_name, d.kind) for d in source.definitions}
    assert {("Cart", "class"), ("Cart.Cart", "method"), ("Cart.Count", "method"), ("Cart.Total", "method"), ("Cart.Total.Twice", "function"), ("Cart.Line", "class"),
            ("IStore", "type"), ("IStore.Save", "method"), ("Kind", "type")} <= names
    assert {"Twice", "Trim", "Total", "Cart"} <= source.called and source.test_names == ["Adds", "B"] and source.clean
    assert [(i.source, i.names) for i in source.imports] == [("System.Math", []), ("Shop.Text.JsonParser", ["Json"]), ("Shop.Data", []), ("Shop", [])]
    assert next(d for d in source.definitions if d.name == "Total").parameters == ["int a", "string b"]


def test_a_using_leads_to_the_files_whose_types_are_used(tmp_path):
    pack = CSharpPack(write(tmp_path, {
        "src/Parser.cs": "namespace Shop.Text;\npublic class Parser { }\n", "src/Printer.cs": "namespace Shop.Text;\npublic class Printer { }\n",
        "src/Extensions.cs": "namespace Shop.Text;\npublic static class Extensions { public static string Shout(this string s) => s; }\n",
        "src/Core.cs": "namespace Shop;\npublic class Core { }\n",
        "tests/A.cs": 'using Shop.Text;\nnamespace Shop.Tests;\nclass A { void F() { new Parser(); "a".Shout(); new Core(); } }\n'}))
    assert set(pack.resolve("Shop.Text", "tests/A.cs")) == {"src/Parser.cs", "src/Extensions.cs"}
    assert pack.resolve("Shop", "tests/A.cs") == ["src/Core.cs"]  # an enclosing namespace needs no using
    assert pack.resolve("System", "tests/A.cs") == []
    write(tmp_path, {"tests/A.cs": "using Shop.Text;\nclass A { Printer longer_than_before_so_the_size_changes; }\n"})
    assert pack.resolve("Shop.Text", "tests/A.cs") == ["src/Printer.cs"]


@pytest.mark.parametrize("line, name, found", [
    ("    public static List<Interval> Merge(IEnumerable<Interval> items)", "Merge", True), ("public record Interval(int Start, int End);", "Interval", True),
    ("    internal sealed partial class Parser<T>", "Parser", True), ("    public int Count { get; set; }", "Count", True), ("    [Fact] public void Works()", "Works", True),
    ("    public Parser(string text)", "Parser", True), ("        var x = Merge(items);", "Merge", False), ("        // the Merge method", "Merge", False),
])
def test_definition_pattern(tmp_path, line, name, found):
    assert (re.search(CSharpPack(str(tmp_path)).definition_pattern(name), line) is not None) is found


def test_stack_traces(tmp_path):
    trace = ("System.InvalidOperationException: Sequence contains no elements\n   at System.Linq.ThrowHelper.ThrowNoElementsException()\n"
             "   at Shop.Cart.First() in C:\\src\\Shop\\Cart.cs:line 12")
    assert CSharpPack(str(tmp_path)).stack_traces(f"It fails:\n\n{trace}\n\nPlease fix.") == [trace]


# Reports

IN_TEST = "   at Shop.Tests.A.Works() in /workspace/tests/A.cs:line 5"


@pytest.mark.parametrize("message, stack, expected", [
    ("Assert.Equal() Failure: Values differ\nExpected: 1", IN_TEST, "AssertionException"),
    ("  Expected: 2\n  But was:  1\n", IN_TEST, "AssertionException"),
    ("Assert.AreEqual failed. Expected:<1>. Actual:<2>.", IN_TEST, "AssertionException"),
    ("Shouldly.ShouldAssertException : 1\n    should be", IN_TEST, "ShouldAssertException"),
    ("Xunit.Sdk.XunitException : Expected x to be 1", IN_TEST, "AssertionException"),
    ("System.FormatException : The input string 'x' was not in a correct format.", IN_TEST, "FormatException"),
    ("Test method Shop.Tests.A.Works threw exception: \nSystem.NullReferenceException: Object reference not set", IN_TEST, "NullReferenceException"),
    ("System.MissingMethodException : Method not found: 'Void Shop.Cart.Add()'.", IN_TEST, "MissingMethodException (method not found)"),
    ("System.MissingMethodException : Cannot dynamically create an instance of type 'X'.", IN_TEST, "MissingMethodException"),
    ("System.IO.FileNotFoundException : Could not load file or assembly 'X'", IN_TEST, "AssemblyLoadException"),
    ("System.IO.FileNotFoundException : Could not find file 'x.txt'", IN_TEST, "FileNotFoundException"),
    ("Test execution timed out after 100 milliseconds", IN_TEST, "TestTimeoutException"),
    ("TearDown : System.Exception : down", IN_TEST, "Exception"),
    ("Unable to create the order", IN_TEST, "AssertionException"),
    ("Elapsed time of 301ms exceeds maximum of 50ms", "", None),
])
def test_the_failure_type(message, stack, expected):
    assert failure(message, stack)[0] == expected


def test_types_that_never_count_and_types_that_always_do(tmp_path):
    pack = CSharpPack(str(tmp_path))
    broken = [failure(f"System.{m}", IN_TEST)[0] for m in (
        "MissingMethodException : Method not found: 'x'", "MissingFieldException : Field not found: 'x'", "TypeLoadException : Could not load type 'x'",
        "IO.FileNotFoundException : Could not load file or assembly 'x'", "BadImageFormatException : x")]
    assert set(broken) <= pack.forbidden_failures
    assert {"AssertionException", "ShouldAssertException"} <= pack.assertion_failures


def test_the_location_is_the_innermost_file_of_the_repository(tmp_path):
    pack = CSharpPack(write(tmp_path, {"src/Cart.cs": "", "tests/A.cs": ""}))
    stack = ("   at Lib.Guard() in /_/lib/Guard.cs:line 3\n   at System.Linq.Enumerable.First()\n   at Shop.Cart.First() in /workspace/src/Cart.cs:line 12\n" + IN_TEST)
    found, = report(pack, case("System.InvalidOperationException : x", stack))
    assert (found.outcome, found.exception_type, found.failure_location) == (FAILED, "InvalidOperationException", "src/Cart.cs")
    assert pack.location_kind(found.failure_location, str(tmp_path), "tests/A.cs") == "repo"
    assert report(pack, case("System.Exception : x", "   at Lib.X() in /_/lib/Guard.cs:line 3"))[0].failure_location == "/_/lib/Guard.cs"


def test_outcomes_and_names(tmp_path):
    pack = CSharpPack(str(tmp_path))
    cases = report(pack, case(outcome="Passed"), case(outcome="NotExecuted", name="B"), case(outcome="Inconclusive", name="C"), case(outcome="Timeout", name="D"),
                   case(outcome="Passed", name="Row"), case("x", IN_TEST, name="Row"))
    assert {c.test_id: c.outcome for c in cases} == {
        "Shop.Tests::Shop.Tests.A::Works": PASSED, "Shop.Tests::Shop.Tests.A::B": SKIPPED, "Shop.Tests::Shop.Tests.A::C": SKIPPED, "Shop.Tests::Shop.Tests.A::D": ERROR,
        "Shop.Tests::Shop.Tests.A::Row": FAILED, "Shop.Tests::Shop.Tests.A::Row #2": PASSED}


def test_a_run_that_ends_badly_is_never_a_pass(tmp_path):
    pack = CSharpPack(str(tmp_path))
    assert [c.outcome for c in report(pack, case(outcome="Passed"), exit_code=1)] == [PASSED, ERROR]
    with pytest.raises(Exception, match="not readable"):
        pack.parse_report(None, b"{}", 0)


@pytest.mark.parametrize("message", ["OneTimeSetUp: System.Exception : once", "Class fixture type 'P.Bad' threw in its constructor",
                                     "Initialization method P.C.S threw exception. System.Exception: setup.", "Unable to create instance of class P.E. Error: x", "The following constructor parameters did not have matching fixture data: Db db"])
def test_a_broken_fixture_is_an_error(tmp_path, message):
    assert report(CSharpPack(str(tmp_path)), case(message, IN_TEST))[0].outcome == ERROR


# Running

def test_the_suite_leaves_out_what_did_not_build_before(workspace):
    write(workspace, {"tests/Other.Tests/Other.Tests.csproj": fx.project().files[TESTS]})
    pack = CSharpPack(workspace)
    other = "tests/Other.Tests/Other.Tests.csproj"
    sandbox = FakeSandbox(pack, {TESTS: {"framework": "net8.0", "engine": "vstest"}, other: {"error": "it does not build"}})
    command, path = pack.suite_command(sandbox, str(pack.command), ".cerberus/r.json")
    assert path == ".cerberus/r.json" and f"--project={TESTS}" in command and "Other.Tests" not in command
    pack.suite_command(sandbox, str(pack.command), ".cerberus/r.json")
    assert len(sandbox.commands) == 1  # asked once, before the patch


def test_the_reproduction_runs_alone_in_its_project(workspace):
    pack = CSharpPack(workspace)
    path = pack.reproduction_path(workspace, fx.project().reproduction)
    assert path == "tests/Shop.Text.Tests/CerberusReproduceTests.cs"
    write(workspace, {path: fx.project().reproduction})
    sandbox = FakeSandbox(pack, reproduction=path)
    command = pack.reproduction_command(sandbox, path, ".cerberus/r.json")
    assert "--class=Shop.Text.Tests.NestedIntervalTests" in command and "--targets=.cerberus/reproduction.targets" in command
    assert "IntervalsTests.cs\"" not in sandbox.files[".cerberus/reproduction.targets"].replace("CerberusReproduceTests", "")


def test_the_old_version_of_the_same_test_file_is_left_out_of_the_build(workspace):
    project = fx.with_new_test()
    pack = CSharpPack(workspace)
    path = pack.reproduction_path(workspace, project.reproduction, project.reproduction_name)
    write(workspace, {path: project.reproduction})
    sandbox = FakeSandbox(pack, reproduction=path)
    pack.reproduction_command(sandbox, path, "r.json")
    assert '<Compile Remove="$([System.IO.Path]::GetFullPath($(MSBuildThisFileDirectory)..))/tests/Shop.Text.Tests/IntervalsTests.cs" />' in sandbox.files[".cerberus/reproduction.targets"]
    # The project's own file runs without the reproduction test.
    pack.reproduction_command(sandbox, project.test_path, "r.json")
    assert "CerberusReproduceTests.cs" in sandbox.files[".cerberus/reproduction.targets"].split("Compile Include")[0]


def test_the_test_project_that_fits_is_chosen(tmp_path):
    xunit, nunit = fx.project(), fx.project("nunit")
    pack = CSharpPack(write(tmp_path, {"tests/A.Tests/A.Tests.csproj": xunit.files[TESTS], "tests/A.Tests/T.cs": xunit.files[xunit.test_path],
                                       "tests/B.Tests/B.Tests.csproj": nunit.files[TESTS], "tests/B.Tests/T.cs": nunit.files[nunit.test_path]}))
    assert pack.reproduction_path(str(tmp_path), nunit.reproduction).startswith("tests/B.Tests/")
    assert pack.reproduction_path(str(tmp_path), xunit.reproduction).startswith("tests/A.Tests/")
    assert pack.reproduction_path(str(tmp_path), xunit.reproduction, "tests/B.Tests/New.cs").startswith("tests/B.Tests/")


@pytest.mark.parametrize("code", [
    "class Hook { [System.Runtime.CompilerServices.ModuleInitializer] internal static void Run() { } }", "[SetUpFixture] public class Setup { }",
    "[assembly: Xunit.CollectionBehavior(DisableTestParallelization = true)]"])
def test_new_code_that_runs_around_other_tests_is_refused(workspace, code):
    pack = CSharpPack(workspace)
    path = "tests/Shop.Text.Tests/CerberusReproduceTests.cs"
    write(workspace, {path: fx.project().reproduction, "tests/Shop.Text.Tests/Hook.cs": code})
    with pytest.raises(ValueError, match="changes how the other tests run"):
        pack.reproduction_command(FakeSandbox(pack, reproduction=path), path, "r.json")
    assert pack.suite_command(FakeSandbox(pack), str(pack.command), "r.json") is None


def test_an_issue_with_a_csharp_block():
    body = f"It is wrong.\n\n```csharp\n{fx.project().reproduction}```\n"
    assert extract_reproduction_test(body) == fx.project().reproduction and reproduction_test_name(body) == "ReproduceTests.cs"
    assert reproduction_test_problem("```csharp\nvar x = 1;\n```")


# The helper that runs in the container

@pytest.mark.parametrize("names, chosen", [
    (["net48", "net10.0", "net8.0"], "net10.0"), (["net11.0", "net9.0"], "net9.0"), (["net8.0-windows", "netstandard2.0"], None),
    (["net472"], None), (["netcoreapp3.1"], "netcoreapp3.1"), (["net10.0", "net9.0"], "net10.0")])
def test_the_target_framework(names, chosen):
    assert csharp_tests.pick_framework(names) == chosen


def test_how_the_tests_are_started():
    assert csharp_tests.pick_engine(["microsoft.net.test.sdk", "xunit.v3", "xunit.runner.visualstudio"], {}) == "vstest"
    assert csharp_tests.pick_engine(["xunit.v3"], {}) == "xunit3"
    assert csharp_tests.pick_engine(["xunit.v3"], {"UseMicrosoftTestingPlatformRunner": "true"}) == "xunit3-platform"
    platform = {"IsTestingPlatformApplication": "true"}
    assert csharp_tests.pick_engine(["tunit", "microsoft.testing.extensions.trxreport"], platform) == "platform"
    assert csharp_tests.pick_engine(["tunit"], platform) == ""  # it could not report its results


def test_reading_trx(tmp_path):
    path = tmp_path / "a.trx"
    path.write_text("""<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"><Results>
      <UnitTestResult testId="1" testName="Works" outcome="Failed"><Output><ErrorInfo><Message>no</Message><StackTrace>at x</StackTrace></ErrorInfo></Output></UnitTestResult>
      <UnitTestResult testId="2" testName="Rows" outcome="Failed"><InnerResults><UnitTestResult testId="2" testName="Rows (1)" outcome="Passed" />
      <UnitTestResult testId="2" testName="Rows (2)" outcome="Failed" /></InnerResults></UnitTestResult></Results>
      <TestDefinitions><UnitTest id="1"><TestMethod className="Shop.A, Shop.Tests, Version=1.0" /></UnitTest><UnitTest id="2"><TestMethod className="Shop.B" /></UnitTest></TestDefinitions>
    </TestRun>""", encoding="utf-8")
    assert [(c["class"], c["name"], c["outcome"], c["message"]) for c in csharp_tests.read_trx(str(path))] == [
        ("Shop.A", "Works", "Failed", "no"), ("Shop.B", "Rows (1)", "Passed", ""), ("Shop.B", "Rows (2)", "Failed", "")]


@pytest.mark.parametrize("code, outcomes, classes, expected", [
    (0, ["Passed"], [], [("A", "Passed")]), (1, ["Failed"], [], [("A", "Failed")]), (1, ["Passed"], [], [("A", "Passed"), ("", "Error")]),
    (1, ["Passed"], ["A"], [("A", "Passed"), ("", "Error")]), (1, ["Failed"], ["B"], []), (1, None, [], None)])
def test_the_merged_report(tmp_path, monkeypatch, code, outcomes, classes, expected):
    def execute(command):
        if command[1] == "build":
            return 0, ""
        folder = next(a.split("=", 1)[1] for a in command if a.startswith("-p:VSTestResultsDirectory="))
        if outcomes is not None:
            results = "".join(f'<UnitTestResult testId="{i}" testName="A.T{i}" outcome="{o}" />' for i, o in enumerate(outcomes))
            tests = "".join(f'<UnitTest id="{i}"><TestMethod className="A" /></UnitTest>' for i in range(len(outcomes)))
            with open(os.path.join(folder, "r.trx"), "w", encoding="utf-8") as f:
                f.write(f"<TestRun><Results>{results}</Results><TestDefinitions>{tests}</TestDefinitions></TestRun>")
        return code, "output"

    monkeypatch.setattr(csharp_tests, "execute", execute)
    path = tmp_path / "report.json"
    path.write_text("an old report", encoding="utf-8")
    exit_code = csharp_tests.main(["run", f"--report={path}", "--project=a/A.csproj", "--framework=net8.0", "--engine=vstest", *(f"--class={c}" for c in classes)])
    if expected is None:
        assert not path.exists() and exit_code == 1
        return
    assert [(c["class"], c["outcome"]) for c in json.loads(path.read_text(encoding="utf-8"))["cases"]] == expected
    assert exit_code == (0 if all(o == "Passed" for _, o in expected) else 1)


def test_a_failed_build_leaves_no_report(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(csharp_tests, "execute", lambda command: (1, "A.cs(3,1): error CS1002: ; expected [/workspace/a/A.csproj]\nA.cs(3,1): error CS1002: ; expected [/workspace/a/A.csproj]\n"))
    path = tmp_path / "report.json"
    path.write_text("an old report", encoding="utf-8")
    assert csharp_tests.main(["run", f"--report={path}", "--project=a/A.csproj", "--framework=net8.0", "--engine=vstest"]) == 1
    assert not path.exists() and capsys.readouterr().out.count("CS1002") == 1
