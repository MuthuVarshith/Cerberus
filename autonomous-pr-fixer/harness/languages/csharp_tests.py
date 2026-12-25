"""Builds and tests .NET projects inside the sandbox and merges their TRX files into one report.

Cerberus writes this file to `.cerberus/` before each command and runs it there with the image's Python; it uses the
standard library only. It never runs on the host.

    setup PROJECT...                      restore and build; remember what was built
    state PROJECT...                      print what setup found, or work it out
    run --report FILE --project PROJECT --framework TFM --engine ENGINE [--project ...] [--class NAME ...]

A report is written only when every project was built and its tests were run by this very command.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

STATE_FILE = "/opt/cache/cerberus-dotnet.json"  # in the image that setup leaves behind, outside the workspace
NEWEST_RUNTIME = 10
# A reproduction test must not fail to build because of a style rule or a warning; the runs compared are all built alike.
# A path in a stack trace has to be the file's place in the workspace.
PROPERTIES = ["-p:NuGetAudit=false", "-p:RunAnalyzers=false", "-p:EnforceCodeStyleInBuild=false", "-p:TreatWarningsAsErrors=false",
              "-p:CodeAnalysisTreatWarningsAsErrors=false", "-p:MSBuildTreatWarningsAsErrors=false", "-p:WarningsAsErrors=",
              "-p:ContinuousIntegrationBuild=false", "-p:DeterministicSourcePaths=false", "-p:UseSharedCompilation=false",
              "-p:EnableWindowsTargeting=true", "-p:CollectCoverage=false"]
# No MSBuild process may outlive a command.
MSBUILD = ["-nologo", "-m:1", "-nodeReuse:false"]


def execute(command: List[str]) -> Tuple[int, str]:
    done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    return done.returncode, done.stdout


def pick_framework(names: List[str], newest: int = NEWEST_RUNTIME) -> Optional[str]:
    """The newest target framework that runs here. Not .NET Framework, a mobile or Windows target, or a library standard."""
    found = []
    for name in names:
        m = re.match(r"(?:net|netcoreapp)(\d+)\.(\d+)$", name.strip().lower())
        if m and int(m.group(1)) <= newest and (name.strip().lower().startswith("netcoreapp") or int(m.group(1)) >= 5):
            found.append(((int(m.group(1)), int(m.group(2))), name.strip()))
    return max(found)[1] if found else None


def evaluate(project: str, properties: List[str], extra: List[str], items: str = "") -> Dict[str, Any]:
    command = ["dotnet", "msbuild", project, "-nologo", *extra, *(f"-getProperty:{p}" for p in ("MSBuildProjectName", *properties))]
    code, out = execute(command + ([f"-getItem:{items}"] if items else []))
    try:
        data = json.loads(out[out.index("{"):])
    except ValueError:
        return {"error": out.strip()[-1500:] or f"msbuild ended with exit code {code}"}
    return {**data.get("Properties", {}), "items": [i.get("Identity", "").lower() for i in data.get("Items", {}).get(items, [])]}


def frameworks(project: str, extra: List[str]) -> Dict[str, Any]:
    found = evaluate(project, ["TargetFramework", "TargetFrameworks"], extra)
    if "error" in found:
        return {"error": found["error"]}
    names = [n for n in (found["TargetFrameworks"] or found["TargetFramework"]).split(";") if n.strip()]
    chosen = pick_framework(names)
    return {"framework": chosen} if chosen else {
        "error": f"none of its target frameworks ({', '.join(names) or 'none found'}) runs in the sandbox, which has .NET 8 to {NEWEST_RUNTIME} on Linux"}


def pick_engine(packages: List[str], properties: Dict[str, Any]) -> str:
    """How the project's tests are started: through VSTest, or because it is its own test program, directly."""
    adapters = ("xunit.runner.visualstudio", "nunit3testadapter", "mstest.testadapter", "mstest")
    if "microsoft.net.test.sdk" in packages and (any(a in packages for a in adapters) or properties.get("IsTestingPlatformApplication", "").lower() != "true"):
        return "vstest"
    if any(p.startswith("xunit.v3") for p in packages):
        return "xunit3-platform" if properties.get("UseMicrosoftTestingPlatformRunner", "").lower() == "true" else "xunit3"
    if properties.get("IsTestingPlatformApplication", "").lower() != "true":
        return "vstest"
    return "platform" if "microsoft.testing.extensions.trxreport" in packages else ""  # without it there is no report


def build(project: str, framework: str, options: List[str]) -> Tuple[bool, str]:
    code, out = execute(["dotnet", "build", project, "--no-restore", "-f", framework, "-v", "q", *MSBUILD, *PROPERTIES, *options])
    if code == 0:
        return True, ""
    errors = list(dict.fromkeys(re.sub(r"\s*\[[^\]]*proj[^\]]*\]$", "", line.strip()) for line in out.splitlines() if re.search(r"\berror\b", line)))
    return False, "\n".join(errors[:20])[:4000] or out[-3000:]


def describe(project: str, framework: str, options: List[str]) -> Dict[str, Any]:
    return evaluate(project, ["TargetPath", "IsTestingPlatformApplication", "UseMicrosoftTestingPlatformRunner"],
                    [f"-p:TargetFramework={framework}", *PROPERTIES, *options], "PackageReference")


def setup(projects: List[str], framework: str, options: List[str]) -> int:
    state: Dict[str, Dict[str, Any]] = {}
    for project in projects:
        code, out = execute(["dotnet", "restore", project, *MSBUILD, *PROPERTIES, *options])
        found = {"error": "restore failed: " + out.strip()[-1500:]} if code else {"framework": framework} if framework else frameworks(project, options)
        if "error" not in found:
            built, errors = build(project, found["framework"], options)
            found = engine(project, found["framework"], options) if built else {"error": "it does not build: " + errors}
        state[project] = found
        print(f"{project}: {found.get('framework') or found['error']}", flush=True)
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f)
    return 0 if any("error" not in s for s in state.values()) else 1


def engine(project: str, framework: str, options: List[str]) -> Dict[str, Any]:
    facts = describe(project, framework, options)
    chosen = pick_engine(facts.get("items", []), facts)
    return {"framework": framework, "engine": chosen} if chosen else {
        "error": "its tests need the package Microsoft.Testing.Extensions.TrxReport to report their results"}


def state_of(projects: List[str], framework: str, options: List[str]) -> Dict[str, Dict[str, Any]]:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            known = json.load(f)
    except (OSError, ValueError):
        known = {}
    result = {}
    for project in projects:
        found = known.get(project)
        if found is None:  # a setup of the user's own
            found = {"framework": framework} if framework else frameworks(project, options)
            if "error" not in found:
                found = engine(project, found["framework"], options)
        result[project] = found
    return result


def read_trx(path: str) -> List[Dict[str, str]]:
    root = ET.parse(path).getroot()
    space = root.tag[:root.tag.index("}") + 1] if root.tag.startswith("{") else ""
    classes = {}
    for test in root.iter(f"{space}UnitTest"):
        method = test.find(f"{space}TestMethod")
        if method is not None:
            classes[test.get("id")] = (method.get("className") or "").split(",")[0]
    cases: List[Dict[str, str]] = []

    def add(result: Any, owner: str) -> None:
        owner = classes.get(result.get("testId")) or owner
        inner = result.find(f"{space}InnerResults")
        if inner is not None and len(inner):  # the rows of a data-driven test
            for row in inner:
                add(row, owner)
            return
        info = result.find(f"{space}Output/{space}ErrorInfo")
        cases.append({"class": owner, "name": result.get("testName") or "", "outcome": result.get("outcome") or "",
                      "message": (info.findtext(f"{space}Message") or "" if info is not None else "")[:8000],
                      "stack": (info.findtext(f"{space}StackTrace") or "" if info is not None else "")[:8000]})

    results = root.find(f"{space}Results")
    for result in results if results is not None else []:
        if result.tag == f"{space}UnitTestResult":
            add(result, "")
    return cases


def test_command(project: str, framework: str, engine_name: str, options: List[str], results: str, classes: List[str],
                 test_filter: str, settings: str) -> List[str]:
    by_class = "|".join(f"FullyQualifiedName~{c}" for c in classes)
    chosen = by_class or test_filter
    if engine_name == "vstest":
        # `dotnet test` without its choice of test platform, which global.json can turn to one that knows no VSTest adapter.
        return ["dotnet", "msbuild", project, "-t:VSTest", f"-p:TargetFramework={framework}", "-p:VSTestNoBuild=true", "-p:VSTestLogger=trx",
                "-p:TestingPlatformDotnetTestSupport=false", f"-p:VSTestResultsDirectory={results}", *MSBUILD, *PROPERTIES, *options,
                *([f"-p:VSTestTestCaseFilter={chosen.replace('%', '%25').replace(';', '%3B').replace(',', '%2C')}"] if chosen else []),
                *([f"-p:VSTestSetting={os.path.abspath(settings)}"] if settings else [])]
    program = ["dotnet", describe(project, framework, options).get("TargetPath", "")]
    if engine_name == "xunit3":
        return program + ["-trx", os.path.join(results, "results.trx"), *(a for c in classes for a in ("-class", c))]
    if engine_name == "xunit3-platform":
        return program + ["--report-xunit-trx", "--report-xunit-trx-filename", "results.trx", "--results-directory", results,
                          *(["--filter-class", *classes] if classes else [])]
    return program + ["--report-trx", "--report-trx-filename", "results.trx", "--results-directory", results]


def belongs(name: str, classes: List[str]) -> bool:
    """Whether a test class is one of `classes`, one nested in it, or a generic or parametrised form of it."""
    return any(name == c or (name.startswith(c) and name[len(c)] in "+.(`<") for c in classes)


def run(args: argparse.Namespace) -> int:
    if os.path.exists(args.report):
        os.unlink(args.report)
    if args.targets:
        args.option.append(f"-p:CustomAfterMicrosoftCommonTargets={os.path.abspath(args.targets)}")
    plans = list(zip(args.project, args.framework, args.engine))
    for project, framework, _ in plans:
        built, errors = build(project, framework, args.option)
        if not built:
            print(f"{project} does not build:\n{errors}")
            return 1
    cases: List[Dict[str, str]] = []
    for project, framework, engine_name in plans:
        results = tempfile.mkdtemp(prefix="cerberus-trx-")
        try:
            code, out = execute(test_command(project, framework, engine_name, args.option, results, args.classes, args.filter, args.settings))
            print(out[-6000:], flush=True)
            files = glob.glob(os.path.join(results, "**", "*.trx"), recursive=True)
            found = [case for path in sorted(files) for case in read_trx(path)]
        finally:
            shutil.rmtree(results, ignore_errors=True)
        if not files and code and code != 8:  # 8: the test platform found no test
            print(f"{project}: the test run ended with exit code {code} and wrote no results")
            return 1
        explained = not code or (code == 8 and not found) or any(case["outcome"] in ("Failed", "Error", "Timeout", "Aborted") for case in found)
        if args.classes:
            found = [case for case in found if belongs(case["class"], args.classes)]
        if not explained:  # the test process died: what it left behind is not all there is
            found.append({"class": "", "name": "test run", "outcome": "Error", "message": f"the test run ended with exit code {code}", "stack": ""})
        cases += [{**case, "project": os.path.splitext(os.path.basename(project))[0]} for case in found]
    with open(args.report + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"cases": cases}, f)
    os.replace(args.report + ".tmp", args.report)
    return 1 if any(case["outcome"] not in ("Passed", "NotExecuted", "Inconclusive") for case in cases) else 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("setup", "state"):
        sub = commands.add_parser(name)
        sub.add_argument("projects", nargs="+")
        sub.add_argument("--framework", default="")
        sub.add_argument("--option", action="append", default=[])
    sub = commands.add_parser("run")
    sub.add_argument("--report", required=True)
    for name in ("--project", "--framework", "--engine"):
        sub.add_argument(name, action="append", required=True)
    sub.add_argument("--class", dest="classes", action="append", default=[])
    sub.add_argument("--option", action="append", default=[])
    sub.add_argument("--filter", default="")
    sub.add_argument("--settings", default="")
    sub.add_argument("--targets", default="", help="an MSBuild file that every project of the build imports")
    args = parser.parse_args(argv)
    # Also for what the project's own tests start: a restore without the network would record a failed audit, which fails the next build.
    os.environ["NuGetAudit"] = "false"
    if args.command == "run":
        return run(args)
    if args.command == "setup":
        return setup(args.projects, args.framework, args.option)
    print(json.dumps(state_of(args.projects, args.framework, args.option)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
