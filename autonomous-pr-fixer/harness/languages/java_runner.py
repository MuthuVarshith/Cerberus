"""Runs Maven or Gradle inside the sandbox and writes one report. Copied into `.cerberus/`; standard library only.

    python java_run.py --report FILE [--reproduction PATH [--as PATH]] [--directory DIR] -- mvn -o test

The build runs in a fresh copy of the workspace without earlier classes and reports, so neither can be mistaken for
results of this run, and a build that is killed leaves the workspace as it was. The reproduction test is left out of the
copy, or with `--as` stands there under the file name its class needs, in place of the project's file of that name.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

BUILD_FILES = ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")
OLD_OUTPUT = {"target": {"classes", "test-classes", "surefire-reports", "failsafe-reports", "maven-status"},
              "build": {"classes", "test-results", "reports", "tmp"}}
REPORT_DIRS = (("target", "surefire-reports"), ("target", "failsafe-reports"), ("build", "test-results"))
MAX_TEXT = 20_000
#: Surefire logs these, and with testFailureIgnore still calls the build a success.
CRASH = re.compile(r"The forked VM terminated without|There was a timeout or other error in the fork|ExecutionException .*fork")


def copy_workspace(source: str, target: str) -> None:
    def ignore(directory: str, names: list) -> set:
        parent, name = os.path.split(directory)
        skip = {n for n in names if directory == source and n in (".git", ".cerberus")}
        if name in OLD_OUTPUT and any(os.path.isfile(os.path.join(parent, b)) for b in BUILD_FILES):
            skip |= OLD_OUTPUT[name] & set(names)
        return skip

    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target, symlinks=True, ignore=ignore)
    if os.path.isdir(os.path.join(source, ".git")):  # some builds read the commit
        os.symlink(os.path.join(source, ".git"), os.path.join(target, ".git"))


def read_reports(root: str) -> list:
    cases = []
    for directory, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in (".git", "node_modules"))
        parts = os.path.relpath(directory, root).split(os.sep)
        where = next((i for i in range(len(parts) - 1) if tuple(parts[i:i + 2]) in REPORT_DIRS), None)
        if where is None:
            continue
        for name in sorted(files):
            if not (name.startswith("TEST-") and name.endswith(".xml")):
                continue
            for case in ET.parse(os.path.join(directory, name)).getroot().iter("testcase"):
                row = {"module": "/".join(parts[:where]), "class": case.get("classname") or "", "name": case.get("name") or "", "outcome": "passed"}
                for child in case:
                    if child.tag in ("failure", "error", "skipped"):
                        row.update(outcome=child.tag, type=child.get("type") or "", message=(child.get("message") or "")[:4000],
                                   details=(child.text or "")[:MAX_TEXT])
                        break
                cases.append(row)
    return cases


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True)
    parser.add_argument("--reproduction")
    parser.add_argument("--as", dest="place")
    parser.add_argument("--directory", default=".")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    workspace = os.getcwd()
    report = os.path.join(workspace, args.report)
    copy = os.path.join("/var/tmp", "cerberus-java-" + hashlib.sha256(workspace.encode()).hexdigest()[:12])
    copy_workspace(workspace, copy)
    if args.reproduction:
        test = os.path.join(copy, args.reproduction)
        if args.place:
            os.replace(test, os.path.join(copy, args.place))
        elif os.path.exists(test):
            os.remove(test)

    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    crashed = False
    process = subprocess.Popen(command, cwd=os.path.join(copy, args.directory), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, errors="replace")
    for line in process.stdout or ():
        sys.stdout.write(line)
        crashed = crashed or bool(CRASH.search(line))
    code = process.wait()
    cases = read_reports(copy)
    if cases:  # none: nothing compiled or nothing ran, which is no evidence, so no report
        with open(report, "w", encoding="utf-8") as f:
            json.dump({"crashed": crashed, "cases": cases}, f)
    return code or int(crashed)


if __name__ == "__main__":
    sys.exit(main())
