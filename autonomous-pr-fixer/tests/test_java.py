"""The Java pack without Docker: projects, commands, source files, reports."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from github.issue_commands import extract_reproduction_test, reproduction_test_name
from harness.junit import ERROR, FAILED, PASSED, JUnitReportError
from harness.languages import detect_language, java_runner, java_source
from harness.languages.java import JavaPack
from harness.scope_gate import is_test_path
from tests import java_fixtures as fx


class Sandbox:
    def __init__(self, root, reproduction=None):
        self.workspace_dir, self.reproduction_test_path = str(root), reproduction

    def ensure_harness_dir(self):
        os.makedirs(os.path.join(self.workspace_dir, ".cerberus"), exist_ok=True)

    def write_file(self, path, text):
        with open(os.path.join(self.workspace_dir, path), "w", encoding="utf-8") as f:
            f.write(text)


def _write(root, files):
    for path, text in files.items():
        full = os.path.join(str(root), path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)
    return str(root)


@pytest.fixture
def modules(tmp_path):
    return JavaPack(_write(tmp_path, fx.project("modules").files))


def test_detection(tmp_path):
    assert detect_language(_write(tmp_path, {"pom.xml": "<project/>"})) == "java"
    assert detect_language(str(tmp_path), "x/FooTest.java") == "java"


@pytest.mark.parametrize("command, expected", [
    ("./mvnw -q clean verify -Pfast", "mvn verify -q -Pfast"),
    ("cd server && mvn test -pl core", "cd server && mvn test -pl core"),
    ("gradle -x lint check", "gradle check -x lint"),
    ("mvn test && curl example.org", None),
    ("mvn test > log", None),
    ("make test", None),
])
def test_configured_commands(tmp_path, command, expected):
    build = JavaPack(str(tmp_path), command).build
    assert (str(build) if build else None) == expected


def test_unknown_build(tmp_path):
    plan = JavaPack(_write(tmp_path, {"build.xml": "<project/>"})).setup_plan(None)
    assert plan.install_commands == [] and "supported are Maven and Gradle" in plan.reason


def test_setup_runs_one_test_per_module_online(modules):
    command = modules.setup_plan(None).install_commands[0]
    assert "-Dtest=org.example.IntervalsTest" in command and " -o " not in command


def test_reproduction_runs_offline_in_its_module_under_its_class_name(modules):
    path = modules.reproduction_path(modules.workspace_dir, fx.REPRODUCTION, "IntervalsTest.java")
    assert path == "core/src/test/java/org/example/CerberusReproduceTest.java" and is_test_path(path)
    _write(modules.workspace_dir, {path: fx.REPRODUCTION})
    command = modules.reproduction_command(Sandbox(modules.workspace_dir, path), path, ".cerberus/red-1.json")
    assert "--as core/src/test/java/org/example/IntervalsTest.java" in command
    assert " -o " in command and "-Dtest=org.example.IntervalsTest -pl core -am" in command
    suite, _ = modules.suite_command(Sandbox(modules.workspace_dir, path), "mvn test", ".cerberus/s.json")
    assert f"--reproduction {path}" in suite and "--as" not in suite and "-Dtest" not in suite


def test_gradle_runs_in_the_module(tmp_path):
    files = {"settings.gradle": "", "gradlew": "", "gradle/wrapper/gradle-wrapper.jar": "", "lib/build.gradle": "",
             "lib/src/test/java/a/BTest.java": "package a;\nclass BTest { @org.junit.jupiter.api.Test void x() {} }\n"}
    pack = JavaPack(_write(tmp_path, files))
    command = pack.reproduction_command(Sandbox(tmp_path), "lib/src/test/java/a/BTest.java", ".cerberus/r.json")
    assert "--directory lib -- ../gradlew --offline" in command and "--tests a.BTest" in command and '"$PWD/.cerberus/java.gradle"' in command


@pytest.mark.parametrize("path, test, setup", [
    ("src/test/java/org/x/Helper.java", True, False),
    ("src/integrationTest/java/A.java", True, False),
    ("src/main/java/org/x/test/Runner.java", False, False),
    ("src/main/java/org/x/Contest.java", False, False),
    ("core/ParserTests.java", True, False),
    ("src/test/resources/junit-platform.properties", True, True),
    ("src/main/python/a.py", False, False),
])
def test_test_files(path, test, setup):
    assert (JavaPack.is_test_path(path), JavaPack.is_test_setup(path)) == (test, setup)


def test_a_package_may_be_called_build(tmp_path):
    root = _write(tmp_path, {"src/main/java/x/build/A.java": "package x.build;", "build/generated/B.java": "", "core/target/classes/C.java": ""})
    assert list(JavaPack.source_files(root)) == ["src/main/java/x/build/A.java"]


def test_reading_a_file():
    source = java_source.read_source("A.java", """package a.b;
import java.util.List;
import static a.c.Util.max;
public class A<T> extends Base {
  private int size = 1;
  record P(int x, int y) { P { check(x); } }
  A(int size) { this.size = size; }
  @Test void works() { new Other().run(); Helper.go(); }
  public void testOld() { }
}
""")
    assert {(d.qualified_name, d.kind) for d in source.definitions} == {
        ("A", "class"), ("A.size", "value"), ("A.P", "class"), ("A.P.P", "method"), ("A.A", "method"), ("A.works", "method"), ("A.testOld", "method")}
    assert source.test_names == ["works", "testOld"]
    assert {"java.util.List", "a.c.Util.max", "a.b.Base", "a.b.Other", "a.b.Helper"} <= {i.source for i in source.imports}


def test_resolving(modules):
    source = "core/src/main/java/org/example/Intervals.java"
    test = "core/src/test/java/org/example/IntervalsTest.java"
    assert modules.resolve("org.example.Intervals.merge", test) == [source] and modules.resolve("java.util.List", test) == []
    assert modules.resolve("org.example.*", test) == [source, test]
    trace = "java.lang.IllegalStateException: x\n\tat org.example.Intervals.merge(Intervals.java:17)\n\tat java.base/java.util.List.of(List.java:1)\n"
    assert modules.referenced_files(trace, modules.workspace_dir) == [source] and modules.stack_traces(trace)


def test_relevance(modules):
    def check(code, issue="merge() is wrong"):
        return modules.check_test_relevance(code, modules.workspace_dir, issue, None, "core/src/test/java/org/example/CerberusReproduceTest.java")

    assert check(fx.REPRODUCTION) is None
    assert "any class" in check("package org.example; class T { @Test void x() { assertEquals(1, 2); } }")
    assert "merge" in check(fx.REPRODUCTION.replace("merge(", "total("))


def _report(pack, *rows, code=0, crashed=False):
    names = ("name", "outcome", "type", "details")
    cases = [{"module": "", "class": "org.example.IntervalsTest", "message": "", **dict(zip(names, row))} for row in rows]
    return pack.parse_report(Sandbox(pack.workspace_dir), json.dumps({"crashed": crashed, "cases": cases}).encode(), code).cases


@pytest.mark.parametrize("name, kind, trace, outcome, exception, location", [
    ("works", "java.lang.NullPointerException", "at java.base/java.util.Objects.requireNonNull(Objects.java:1)\n\tat app//org.example.Intervals.merge(Intervals.java:17)\n\tat "
     "org.example.IntervalsTest.works(IntervalsTest.java:9)", FAILED, "NullPointerException", "repo"),
    ("works", "java.lang.IllegalStateException", "at org.example.IntervalsTest.prepare(IntervalsTest.java:9)", ERROR, "IllegalStateException", "test"),
    ("works", "org.opentest4j.AssertionFailedError", "at org.junit.jupiter.api.Assertions.fail(A.java:1)\n\tat org.example.IntervalsTest.lambda$works$0(IntervalsTest.java:9)",
     FAILED, "AssertionFailedError", "test"),
    ("works", "java.lang.AssertionError", "at org.junit.internal.runners.statements.ExpectException.evaluate(E.java:1)", FAILED, "AssertionError", "unknown"),
    ("[1] a, b", "java.lang.IllegalStateException", "at com.other.Lib.run(Lib.java:3)\n\tat org.example.IntervalsTest.joinsOverlappingIntervals(IntervalsTest.java:9)",
     FAILED, "IllegalStateException", "external"),
    ("works", "java.lang.ExceptionInInitializerError", "at org.example.IntervalsTest.works(I.java:9)\nCaused by: java.lang.ClassNotFoundException: x", FAILED, "ClassNotFoundException", "test"),
    ("warning", "junit.framework.AssertionFailedError", "No tests found in X", ERROR, "AssertionFailedError", "unknown"),
])
def test_failures(modules, name, kind, trace, outcome, exception, location):
    row = (name, "error", kind, f"{kind}: x\n\t{trace}")
    if name == "warning":
        report = {"crashed": False, "cases": [{"module": "", "class": "X", "name": name, "outcome": "failure", "type": kind, "message": trace, "details": ""}]}
        case = modules.parse_report(Sandbox(modules.workspace_dir), json.dumps(report).encode(), 0).cases[0]
    else:
        case = _report(modules, row)[0]
    where = modules.location_kind(case.failure_location, modules.workspace_dir, "core/src/test/java/org/example/IntervalsTest.java")
    assert (case.outcome, case.exception_type, where) == (outcome, exception, location)


def test_an_error_of_the_reproduction_test_is_not_one_of_the_class_it_stands_in_for(modules):
    path = modules.reproduction_path(modules.workspace_dir, fx.REPRODUCTION, "IntervalsTest.java")
    _write(modules.workspace_dir, {path: fx.REPRODUCTION})
    trace = "java.lang.IllegalStateException\n\tat org.example.IntervalsTest.keepsTheEndOfTheOuterInterval(IntervalsTest.java:11)"
    case = _report(modules, ("keepsTheEndOfTheOuterInterval", "error", "java.lang.IllegalStateException", trace))[0]
    assert (case.outcome, case.failure_location) == (FAILED, path)
    assert modules.location_kind("core/src/test/java/org/example/IntervalsTest.java", modules.workspace_dir, path) == "test"


def test_a_failure_hides_behind_no_other_result(modules):
    failed = ("x(A@1a2b3c4d)[1]", "failure", "java.lang.AssertionError", "")
    assert [c.outcome for c in _report(modules, failed, ("x(A@5a2b3c4d)[1]", "passed"))] == [FAILED]
    assert [c.outcome for c in _report(modules, ("x", "passed"), code=1)] == [PASSED, ERROR]
    assert [c.outcome for c in _report(modules, ("x", "passed"), crashed=True)] == [PASSED, ERROR]
    with pytest.raises(JUnitReportError):
        modules.parse_report(Sandbox(modules.workspace_dir), b"{}", 0)


def _run(root, script, *options):
    """The runner with a stand-in for the build."""
    command = [sys.executable, java_runner.__file__, "--report", ".cerberus/r.json", *options, "--", sys.executable, "-c", script]
    code = subprocess.run(command, cwd=root, capture_output=True, timeout=30).returncode
    report = os.path.join(root, ".cerberus", "r.json")
    return code, json.load(open(report, encoding="utf-8")) if os.path.exists(report) else None


REPORT = "import os; os.makedirs('target/surefire-reports'); open('target/surefire-reports/TEST-a.xml', 'w').write('<testsuite><testcase classname=\"A\" name=\"b\"/></testsuite>')"


def test_runner(tmp_path):
    root = _write(tmp_path, {"pom.xml": "", ".cerberus/x": "", "target/surefire-reports/TEST-old.xml": "<testsuite><testcase classname='A' name='old'/></testsuite>",
                             "src/CerberusReproduceTest.java": "new", "src/ATest.java": "old"})
    assert _run(root, "pass") == (0, None)  # an old report is no evidence
    code, report = _run(root, REPORT + "; print('The forked VM terminated without properly saying goodbye')")
    assert code == 1 and report["crashed"] and [c["name"] for c in report["cases"]] == ["b"]
    files = "import os, sys; print(sorted(os.listdir('src')), open('src/ATest.java').read()); sys.exit(0 if (sorted(os.listdir('src')), open('src/ATest.java').read()) == {} else 5)"
    assert _run(root, files.format((["ATest.java"], "old")), "--reproduction", "src/CerberusReproduceTest.java")[0] == 0
    assert _run(root, files.format((["ATest.java"], "new")), "--reproduction", "src/CerberusReproduceTest.java", "--as", "src/ATest.java")[0] == 0
    assert open(os.path.join(root, "src/ATest.java")).read() == "old" and not os.path.exists(os.path.join(root, "target/classes"))


def test_issue_block():
    body = f"Broken.\n\n```java\n{fx.REPRODUCTION}```\n"
    assert extract_reproduction_test(body) == fx.REPRODUCTION and reproduction_test_name(body) == "ReproduceTest.java"
