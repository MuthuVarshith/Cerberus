"""JavaScript test runners: find the one a project uses, run it, and read its results.

Supported: Jest (also through react-scripts), Vitest, Mocha, Node's built-in runner, Angular's `ng test` (with
Vitest or Karma) and Playwright. Karma and Playwright drive a real browser. The command comes
from the `test` script in package.json, or from test.command in .cerberus.yml, and keeps its own options;
only what would stop a run early, watch for changes, update snapshots or measure coverage is dropped.

Every runner reports in the shape of Jest's JSON. Jest and Vitest write that themselves. The others get one of the
reporters below, because their own reports leave out the error type or the test's file.
Nothing is installed into the project.
"""
from __future__ import annotations

import json
import os
import re
import shlex
from dataclasses import dataclass, field, replace
from itertools import takewhile
from typing import Any, Dict, List, Optional, Tuple

from harness.docker_sandbox import CONTAINER_WORKDIR, HARNESS_DIR
from harness.junit import (ERROR, FAILED, MAX_REPORT_BYTES, PASSED, SKIPPED, JUnitReportError, TestCaseResult, TestReport,
                           parse_junit_xml)

JEST, VITEST, MOCHA, NODE = "jest", "vitest", "mocha", "node:test"
ANGULAR, KARMA, PLAYWRIGHT = "ng test", "ng test with Karma", "playwright"
#: These need the sandbox image with Chromium.
BROWSER_KINDS = frozenset({KARMA, PLAYWRIGHT})

MOCHA_REPORTER = f"{HARNESS_DIR}/mocha-reporter.cjs"
NODE_REPORTER = f"{HARNESS_DIR}/node-reporter.mjs"
KARMA_CONFIG = f"{HARNESS_DIR}/karma.conf.cjs"
PLAYWRIGHT_REPORTER = f"{HARNESS_DIR}/playwright-reporter.cjs"
PLAYWRIGHT_BROWSER = f"{HARNESS_DIR}/playwright-browser.cjs"

_MOCHA_REPORTER_SOURCE = r"""
const fs = require('fs');
module.exports = function CerberusReporter(runner, options) {
  const files = new Map();
  const titles = (t) => { const out = []; for (let s = t.parent; s; s = s.parent) if (s.title) out.unshift(s.title); return out; };
  const add = (t, status, err) => {
    const file = t.file || (t.parent && t.parent.file) || (t.ctx && t.ctx.currentTest && t.ctx.currentTest.file) || '';
    if (!files.has(file)) files.set(file, []);
    const stack = err ? String((err && err.stack) || err) : '';
    const message = err && err.message ? String(err.message) : '';
    files.get(file).push({ ancestorTitles: titles(t), title: t.title, status,
      failureMessages: err ? [stack.includes(message) ? stack : (err.name || 'Error') + ': ' + message + '\n' + stack] : [],
      cerberusHook: t.type === 'hook' });
    console.log((status === 'passed' ? '  ok   ' : status === 'failed' ? '  FAIL ' : '  skip ') + [...titles(t), t.title].join(' > '));
    if (err) console.log(stack.split('\n').slice(0, 12).map((l) => '       ' + l).join('\n'));
  };
  runner.on('pass', (t) => add(t, 'passed'));
  runner.on('fail', (t, err) => add(t, 'failed', err || new Error('failed')));
  runner.on('pending', (t) => add(t, 'pending'));
  runner.once('end', () => fs.writeFileSync(options.reporterOptions.output || options.reporterOption.output,
    JSON.stringify({ testResults: [...files].map(([name, assertionResults]) => ({ name, status: 'passed', assertionResults })) })));
};
"""

_NODE_REPORTER_SOURCE = r"""
import path from 'node:path';
export default async function* (source) {
  const files = new Map();
  const names = [];
  const entry = (file) => { if (!files.has(file)) files.set(file, { name: file, status: 'passed', message: '', assertionResults: [] }); return files.get(file); };
  for await (const { type, data } of source) {
    if (type === 'test:start') { names.length = data.nesting; names[data.nesting] = data.name; continue; }
    if (type !== 'test:pass' && type !== 'test:fail') continue;
    const failed = type === 'test:fail';
    const outer = data.details && data.details.error;
    const err = (outer && outer.cause) || outer;
    const file = data.file || '';
    if (data.nesting === 0 && file && path.resolve(data.name) === path.resolve(file)) {
      if (failed) { const f = entry(file); f.status = 'failed'; f.message = 'the test file failed to run'; }
      continue;
    }
    if (outer && outer.failureType === 'subtestsFailed') continue;
    if (data.details && data.details.type === 'suite' && !failed) continue;
    entry(file).assertionResults.push({
      ancestorTitles: names.slice(0, data.nesting), title: data.name,
      status: data.skip !== undefined || data.todo !== undefined ? 'skipped' : failed ? 'failed' : 'passed',
      failureMessages: failed ? [String((err && err.stack) || err)] : [],
      cerberusHook: Boolean(outer && outer.failureType === 'hookFailed'),
    });
  }
  yield JSON.stringify({ testResults: [...files.values()] });
}
"""

# Loads the project's own configuration, then replaces what decides where tests run and how they report. Karma does not
# say which file a test is in.
_KARMA_CONFIG_SOURCE = r"""
const fs = require('fs');
const path = require('path');
const { createRequire } = require('module');
const fromProject = createRequire(path.join(process.cwd(), 'package.json'));

function CerberusReporter() {
  const tests = [];
  const problems = [];
  this.adapters = [];
  this.onSpecComplete = (browser, r) => {
    tests.push({ ancestorTitles: r.suite, title: r.description, status: r.skipped ? 'skipped' : r.success ? 'passed' : 'failed',
      // Jasmine gives a failed expectation as its bare message, and anything thrown with its type in front.
      failureMessages: r.success || r.skipped ? [] : r.log.map((l) => (/^Expected /.test(l) ? 'AssertionError: ' : '') + l) });
    console.log((r.skipped ? '  skip ' : r.success ? '  ok   ' : '  FAIL ') + [...r.suite, r.description].join(' > '));
    if (!r.success && !r.skipped) console.log(r.log.join('\n'));
  };
  this.onBrowserError = (browser, error) => { problems.push(typeof error === 'string' ? error : (error && error.message) || JSON.stringify(error)); };
  this.onRunComplete = () => fs.writeFileSync(process.env.CERBERUS_REPORT, JSON.stringify({ testResults: [
    { name: '', status: problems.length ? 'failed' : 'passed', message: problems.join('\n'), assertionResults: tests }] }));
}

module.exports = (config) => {
  const own = process.env.CERBERUS_KARMA_CONFIG;
  if (own) {
    const loaded = fromProject(path.resolve(own));
    (loaded.default || loaded)(config);
    config.set({ basePath: path.resolve(path.dirname(own), config.basePath || '') });
  } else {
    const webpack = process.env.CERBERUS_KARMA_WEBPACK === '1';
    config.set({ basePath: process.cwd(), frameworks: webpack ? ['jasmine', '@angular-devkit/build-angular'] : ['jasmine'],
      plugins: ['karma-jasmine', 'karma-chrome-launcher', ...(webpack ? ['@angular-devkit/build-angular/plugins/karma'] : [])].map((p) => fromProject(p)) });
  }
  config.set({ customLaunchers: { CerberusChrome: { base: 'ChromeHeadless', flags: ['--no-sandbox'] } }, browsers: ['CerberusChrome'],
    reporters: ['cerberus'], plugins: [...(config.plugins || ['karma-*']), { 'reporter:cerberus': ['type', CerberusReporter] }],
    singleRun: true, autoWatch: false, restartOnFileChange: false });
};
"""

_PLAYWRIGHT_REPORTER_SOURCE = r"""
const fs = require('fs');
module.exports = class {
  constructor() { this.files = new Map(); this.projects = new Set(); this.tests = []; }
  printsToStdio() { return true; }
  entry(file) { if (!this.files.has(file)) this.files.set(file, { name: file, status: 'passed', message: '', assertionResults: [] }); return this.files.get(file); }
  onTestEnd(test, result) {
    const [, project, , ...titles] = test.titlePath();
    this.projects.add(project);
    const outcome = test.outcome();
    const status = outcome === 'skipped' ? 'skipped' : outcome === 'expected' ? 'passed' : 'failed';
    const errors = result.errors.map((e) => e.stack || e.message || String(e.value));
    if (status === 'failed' && !errors.length) errors.push(`Error: the test ended as ${result.status}, expected ${test.expectedStatus}`);
    this.tests.push({ project, file: test.location.file, ancestorTitles: titles.slice(0, -1), title: titles[titles.length - 1], status,
      failureMessages: status === 'failed' ? errors : [] });
    console.log((status === 'passed' ? '  ok   ' : status === 'failed' ? '  FAIL ' : '  skip ') + titles.join(' > '));
    if (status === 'failed') console.log(errors.join('\n'));
  }
  onError(error) {
    const text = error.stack || error.message || String(error.value);
    const f = this.entry((error.location && error.location.file) || '');
    f.status = 'failed';
    f.message += text + '\n';
    console.log(text);
  }
  onEnd() {
    for (const { project, file, ancestorTitles, ...test } of this.tests)
      this.entry(file).assertionResults.push({ ...test, ancestorTitles: this.projects.size > 1 ? [project, ...ancestorTitles] : ancestorTitles });
    fs.writeFileSync(process.env.CERBERUS_REPORT, JSON.stringify({ testResults: [...this.files.values()] }));
  }
};
"""

# Playwright starts the browser build it was released with and looks for it by revision. The sandbox has no network to
# download that build, so the image's Chromium is put in its place.
_PLAYWRIGHT_BROWSER_SOURCE = r"""
const fs = require('fs');
const path = require('path');
const { createRequire } = require('module');
const chromium = process.env.CHROME_BIN;
if (!chromium || !fs.existsSync(chromium)) {
  console.error('These tests need a browser: use the image built from sandbox/browser.Dockerfile.');
  process.exit(1);
}
let from = createRequire(path.join(process.cwd(), 'package.json'));
for (const name of ['@playwright/test', 'playwright']) {
  try { from = createRequire(from.resolve(name + '/package.json')); } catch { /* not a dependency of this one */ }
}
const { browsers } = from(path.join(path.dirname(from.resolve('playwright-core/package.json')), 'browsers.json'));
const places = { 'chromium': ['chrome-linux/chrome', 'chrome-linux64/chrome'],
  'chromium-headless-shell': ['chrome-linux/headless_shell', 'chrome-headless-shell-linux64/chrome-headless-shell'] };
for (const { name, revision } of browsers) {
  for (const place of places[name] || []) {
    const link = path.join(process.env.PLAYWRIGHT_BROWSERS_PATH, `${name.replace(/-/g, '_')}-${revision}`, place);
    fs.mkdirSync(path.dirname(link), { recursive: true });
    if (!fs.existsSync(link)) fs.symlinkSync(chromium, link);
  }
}
"""

_VALUE_OPTIONS = {
    JEST: {"-c", "--config", "-t", "--testNamePattern", "-w", "--maxWorkers", "--env", "--testEnvironment", "--rootDir", "--selectProjects",
           "--testTimeout", "--setupFilesAfterEnv", "--setupFiles", "--testPathIgnorePatterns", "--testMatch", "--testRegex", "--roots",
           "--moduleNameMapper", "--transform", "--preset", "--reporters", "--shard", "--outputFile", "--changedSince"},
    VITEST: {"-c", "--config", "-r", "--root", "--dir", "--project", "--environment", "--pool", "-t", "--testNamePattern", "--mode",
             "--reporter", "--outputFile", "--testTimeout", "--hookTimeout", "--exclude", "--maxWorkers", "--minWorkers", "--shard"},
    MOCHA: {"-r", "--require", "--config", "--package", "-t", "--timeout", "--timeouts", "-u", "--ui", "--extension", "--file", "-g", "--grep",
            "-f", "--fgrep", "--import", "--loader", "--ignore", "--exclude", "-s", "--slow", "-R", "--reporter", "-O", "--reporter-option",
            "--reporter-options", "-j", "--jobs", "--retries", "-n", "--node-option", "--spec"},
    NODE: {"-r", "--require", "--import", "--loader", "--experimental-loader", "--env-file", "-C", "--conditions", "--test-name-pattern",
           "--test-skip-pattern", "--test-reporter", "--test-reporter-destination", "--test-concurrency", "--test-timeout"},
    ANGULAR: {"-c", "--configuration", "--include", "--exclude", "--ts-config", "--main", "--karma-config", "--runner", "--runner-config",
              "--build-target", "--filter", "--setup-files", "--browsers", "--reporters", "--output-file", "--polyfills", "--project"},
    PLAYWRIGHT: {"-c", "--config", "--project", "-g", "--grep", "-G", "--grep-invert", "--timeout", "--global-timeout", "--browser", "--tsconfig",
                 "--repeat-each", "--reporter", "--add-reporter", "-j", "--workers", "--retries", "--output", "--shard", "--max-failures",
                 "--trace", "--ui-host", "--ui-port"},
}
#: Dropped with their value: they stop a run early, watch, rewrite snapshots, measure coverage, or set what Cerberus sets.
_DROPPED = {
    JEST: re.compile(r"--(no-)?(coverage\w*|collectCoverage\w*|watch\w*|json|outputFile|bail|ci|runInBand|maxWorkers|reporters|onlyChanged|"
                     r"changedSince|lastCommit|updateSnapshot|notify|shard|onlyFailures|findRelatedTests)$|-[bwuoif]$"),
    VITEST: re.compile(r"--(no-)?(coverage(\.\w+)*|watch|run|ui|open|reporter|outputFile(\.\w+)?|bail|update|changed|shard|maxWorkers|minWorkers)$|-[wu]$"),
    MOCHA: re.compile(r"--(no-)?(watch(-\w+)*|reporter(-options?)?|parallel|jobs|bail|retries)$|-[wRObjp]$"),
    NODE: re.compile(r"--(test|watch(-\w+)*|test-reporter(-destination)?|test-concurrency|experimental-test-coverage|"
                     r"test-coverage-[\w-]+|test-update-snapshots|test-only)$"),
    ANGULAR: re.compile(r"--(no-)?(watch|browsers|reporters|output-file|outputFile|coverage|code-coverage|codeCoverage|progress|ui|debug|headless|"
                        r"karma-config|karmaConfig)$"),
    PLAYWRIGHT: re.compile(r"--((add-)?reporter|workers|retries|output|shard|max-failures|trace|ui(-host|-port)?|headed|debug|last-failed|only-changed|"
                           r"update-snapshots|forbid-only|pass-with-no-tests|quiet)$|-[jux]$"),
}
_PROGRAMS = {"jest": JEST, "react-scripts": JEST, "vitest": VITEST, "mocha": MOCHA, "_mocha": MOCHA, "ts-mocha": MOCHA, "ng": ANGULAR, "playwright": PLAYWRIGHT}
_ENTRY_FILE = re.compile(r"(^|/)(jest|vitest|_?mocha)(\.m?js)?$")
_OTHER_RUNNERS = ("ava", "tap", "tape", "karma", "uvu", "jasmine", "cypress", "bun", "deno", "web-test-runner", "wtr")
_BUILD_STEP = re.compile(r"\b(build\w*|compile\w*|tsc|transpile|rollup|esbuild|babel|swc|webpack|bundle|tsup|unbuild|generate|codegen)\b")
_NOT_A_BUILD = re.compile(r"--noEmit\b|\b(lint|format|types?:?check|test:types?)\b")
_ASSERTION_LIBRARY = re.compile(r"(?:^|/)node_modules/(?:supertest|chai|should|must|unexpected|expect\.js|power-assert)/")
_ENV_TOKEN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SHELL_ONLY = re.compile(r"[|<>`]|\$\(")


@dataclass
class TestCommand:
    """A parsed test command: `cd project && build && ENV=x program options files`."""
    __test__ = False  # not a pytest test class
    kind: str
    program: List[str]
    options: List[str] = field(default_factory=list)
    files: List[str] = field(default_factory=list)
    env: List[str] = field(default_factory=list)
    before: List[str] = field(default_factory=list)
    directory: str = ""
    others: int = 0  # further test runs in the same script, which are not used
    karma_option: str = "--karma-config"  # what Angular's builder calls it
    karma_config: str = ""  # the project's own
    webpack: bool = False   # Karma through Angular's older builder

    def _render(self, arguments: List[str]) -> str:
        words = " ".join([*(f"{e.split('=', 1)[0]}={shlex.quote(e.split('=', 1)[1])}" for e in self.env),
                          *(shlex.quote(w) for w in self.program), *arguments])
        return " && ".join([*([f"cd {shlex.quote(self.directory)}"] if self.directory else []), *self.before, words])

    def __str__(self) -> str:
        first = {VITEST: ["run"], NODE: ["--test"], ANGULAR: ["--no-watch"], KARMA: ["--no-watch"]}.get(self.kind, [])
        return self._render([*first, *(shlex.quote(o) for o in self.options), *(shlex.quote(f) for f in self.files)])

    def reporting_to(self, report: str, only_file: Optional[str] = None) -> str:
        """The command with its results written to `report` ("$CERBERUS_DIR/..."), for one test file or the whole suite."""
        options = [shlex.quote(o) for o in self.options]
        files = [shlex.quote(f) for f in ([only_file] if only_file else self.files)]
        if self.kind == JEST:
            watch = ["--watchAll=false"] if self.program[-1].endswith("react-scripts") else []
            by_path = ["--runTestsByPath"] if only_file else []
            return self._render([*options, *watch, "--ci", "--coverage=false", "--maxWorkers=2", "--json", f"--outputFile={report}", *by_path, *files])
        if self.kind == VITEST:
            return self._render(["run", *options, "--coverage.enabled=false", "--reporter=default", "--reporter=json",
                                 f"--outputFile.json={report}", *files])
        if self.kind in (ANGULAR, KARMA):
            include = [f"--include={shlex.quote(only_file)}"] if only_file else []
            if only_file:  # the project's own choice of files must not hide this one
                options = [o for o in options if not o.startswith("--include")]
            if self.kind == ANGULAR:
                return self._render([*options, "--no-watch", "--reporters=default", "--reporters=json", f"--output-file={report}", *include])
            settings = (f"export CERBERUS_REPORT={report} CERBERUS_KARMA_CONFIG={shlex.quote(self.karma_config)} "
                        f"CERBERUS_KARMA_WEBPACK={int(self.webpack)}; ")
            return settings + self._render([*options, "--no-watch", self.karma_option + '="$CERBERUS_DIR/karma.conf.cjs"', "--browsers=CerberusChrome",
                                            "--reporters=cerberus", *include])
        if self.kind == PLAYWRIGHT:
            if only_file:  # Playwright reads a file argument as a regular expression
                files = [shlex.quote(re.escape(only_file).replace(r"\-", "-") + "$")]
            settings = (f"export CERBERUS_REPORT={report} PLAYWRIGHT_BROWSERS_PATH=/tmp/cerberus-browsers "
                        "PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS=1; ")
            command = self._render([*options, "--workers=1", "--retries=0", "--output=/tmp/cerberus-playwright",
                                    '--reporter="$CERBERUS_DIR/playwright-reporter.cjs"', *files])
            inside = f"cd {shlex.quote(self.directory)} && " if self.directory else ""
            return f'{settings}({inside}node "$CERBERUS_DIR/playwright-browser.cjs") && {command}'
        if self.kind == MOCHA:
            return self._render([*options, "--reporter", '"$CERBERUS_DIR/mocha-reporter.cjs"', "--reporter-option", f"output={report}", *files])
        return self._render([*options, "--test", "--test-concurrency=2", "--test-reporter=spec", "--test-reporter-destination=stdout",
                             '--test-reporter="$CERBERUS_DIR/node-reporter.mjs"', f"--test-reporter-destination={report}", *files])


def shell_command(command: str) -> str:
    """Add what every run needs: the project's own tools on PATH, plain output, few workers (the sandbox limits processes)."""
    settings = ('export CERBERUS_DIR="$PWD/.cerberus" CI=true NO_COLOR=1 NG_CLI_ANALYTICS=false VITEST_MAX_WORKERS=2 VITEST_MAX_THREADS=2 VITEST_MIN_THREADS=1 '
                'VITEST_MAX_FORKS=2 VITEST_MIN_FORKS=1; export PATH="$PWD/node_modules/.bin:$PATH"; ')
    return settings + re.sub(r"(^|[;&] |\()(cd \S+) && ", r'\1\2 && export PATH="$PWD/node_modules/.bin:$PATH" && ', command)


def _segments(command: str) -> List[str]:
    """Split at && and ; outside quotes."""
    lexer = shlex.shlex(command, posix=False, punctuation_chars="&;")
    lexer.whitespace_split = True
    lexer.commenters = ""
    parts: List[List[str]] = [[]]
    for token in lexer:
        if set(token) <= {"&", ";"}:
            parts.append([])
        else:
            parts[-1].append(token)
    return [" ".join(p) for p in parts if p]


def _split_arguments(kind: str, arguments: List[str]) -> Tuple[List[str], List[str]]:
    options: List[str] = []
    files: List[str] = []
    i = 0
    while i < len(arguments):
        token = arguments[i]
        i += 1
        if token == "--":
            continue
        if not token.startswith("-"):
            files.append(token)
            continue
        name, has_value = (token.split("=", 1)[0], "=" in token) if token.startswith("--") else (token, False)
        value: List[str] = []
        if not has_value and i < len(arguments) and name in _VALUE_OPTIONS[kind]:
            value = [arguments[i]]
            i += 1
        if kind == MOCHA and name == "--spec":  # the same as naming the file
            files += [token.split("=", 1)[1]] if has_value else value
        elif not _DROPPED[kind].search(name):
            options += [token, *value]
    if kind == VITEST and files[:1] and files[0] in ("run", "watch", "dev"):
        files.pop(0)
    if kind == JEST and files[:1] == ["test"]:  # react-scripts test
        files.pop(0)
    return options, files


def _parse_words(words: List[str]) -> Optional[TestCommand]:
    env: List[str] = []
    for i, word in enumerate(words):
        if _ENV_TOKEN.match(word):
            env.append(word)
            continue
        base = word.rsplit("/", 1)[-1]
        if base in _PROGRAMS:
            program, kind, rest = [base], _PROGRAMS[base], words[i + 1:]
            if base == "react-scripts":
                program = [base, "test"]
            if kind in (ANGULAR, PLAYWRIGHT):  # both do more than run tests
                if rest[:1] not in (["test"], ["t"]) or (kind == PLAYWRIGHT and "--list" in rest):
                    return None
                program, rest = [base, "test"], rest[1:]
        elif base in ("node", "tsx"):
            entry = next((j for j in range(i + 1, len(words)) if _ENTRY_FILE.search(words[j]) and "node_modules" in words[j]), None)
            if entry is not None:
                name = _ENTRY_FILE.search(words[entry]).group(2)  # type: ignore[union-attr]
                program, kind, rest = [base, *words[i + 1:entry + 1]], _PROGRAMS[name], words[entry + 1:]
            elif "--test" in words[i + 1:]:
                program, kind, rest = [base], NODE, words[i + 1:]
            else:
                return None
        else:
            continue  # a wrapper: npx, cross-env, nyc, c8, dotenv, their options, or another program
        options, files = _split_arguments(kind, rest)
        if kind == ANGULAR:  # `ng test shop` names a project of the workspace, not a file
            program, files = [*program, *files], []
        return TestCommand(kind, program, options, files, env)
    return None


def _script_names(words: List[str], scripts: Dict[str, str]) -> Tuple[List[str], List[str]]:
    """(package.json scripts a command runs, arguments passed on to the last one)."""
    if not words:
        return [], []
    tool, rest = words[0], words[1:]
    if tool in ("run-s", "run-p", "npm-run-all"):
        return [w for w in rest if w in scripts], []
    if tool in ("npm", "pnpm", "yarn"):
        rest = [w for w in rest if w not in ("run", "run-script", "--silent", "-s")]
        if rest and rest[0] == "t":
            rest[0] = "test"
        if rest and rest[0] in scripts:
            extra = rest[1:]
            return [rest[0]], extra[1:] if extra[:1] == ["--"] else ([] if tool == "npm" else extra)
    return [], []


def parse_test_command(command: str, scripts: Optional[Dict[str, str]] = None, _depth: int = 0) -> Optional[TestCommand]:
    """The runner a shell command starts, following package.json scripts. None when it is none of the supported ones.

    A script can start tests several times. The first run of the whole suite counts, or the first run at all
    when each names its files; `others` says how many are left out.
    """
    scripts = scripts or {}
    directory = ""
    before: List[str] = []
    runs: List[TestCommand] = []
    try:
        segments = _segments(command)
        split = [shlex.split(s) for s in segments]
    except ValueError:
        return None
    for segment, words in zip(segments, split):
        if words[:1] == ["cd"] and len(words) == 2 and not directory:
            directory = words[1]
            continue
        if _SHELL_ONLY.search(segment):
            continue
        found = _parse_words(words)
        settings = list(takewhile(lambda w: _ENV_TOKEN.match(w) or w in ("cross-env", "npx"), words))
        env = [w for w in settings if _ENV_TOKEN.match(w)]
        names, extra = _script_names(words[len(settings):], scripts) if found is None else ([], [])
        for name in names if _depth < 4 else []:
            hook = scripts.get(f"pre{name}", "")
            if hook and _BUILD_STEP.search(hook) and not _NOT_A_BUILD.search(hook):
                before.append(hook)
            found = parse_test_command(scripts[name], scripts, _depth + 1)
            if found is not None:
                options, files = _split_arguments(found.kind, extra)
                runs.append(replace(found, options=found.options + options, files=files or found.files, before=before + found.before,
                                    env=env + found.env))
                continue
            if _BUILD_STEP.search(f"{name} {scripts[name]}") and not _NOT_A_BUILD.search(f"{name} {scripts[name]}"):
                before.append(f"npm run {shlex.quote(name)}")
        if found is not None and not names:
            runs.append(replace(found, before=before + found.before))
        if found is None and not names and _BUILD_STEP.search(segment) and not _NOT_A_BUILD.search(segment):
            before.append(segment)
    if not runs:
        return None
    chosen = next((r for r in runs if not r.files), runs[0])
    return replace(chosen, directory=directory or chosen.directory, others=sum(r.others + 1 for r in runs) - 1)


def unsupported_runner(command: str) -> Optional[str]:
    """The test runner a script names that Cerberus cannot read results from."""
    words = re.findall(r"[\w@./-]+", command)
    return next((w for w in words if w.rsplit("/", 1)[-1] in _OTHER_RUNNERS), None)


# Results

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_FRAME = re.compile(r"^\s*at (?:.*?\()?(?P<path>(?:file://)?[^\s()]+?):\d+(?::\d+)?\)?\s*$")
_ERROR_LINE = re.compile(r"^\s*(?:Uncaught )?(?P<name>[A-Za-z_$][\w$.]*(?:Error|Exception))(?: \[[^\]]*\])?(?::|$)")
_OTHER_NAME = re.compile(r"^(?P<name>[A-Z][\w$]*)(?: \[[^\]]*\])?: ")
_MISSING_MODULE = re.compile(r"Cannot find (module|package)|Failed to (resolve import|load url)|ERR_MODULE_NOT_FOUND")


def failure_details(text: str, structured: Any = None) -> Tuple[Optional[str], Optional[str], str]:
    """(error type, file of the innermost frame, first line of the message) of a JavaScript failure with its stack."""
    lines = _ANSI.sub("", text).strip().splitlines()
    first_frame = next((i for i, line in enumerate(lines) if _FRAME.match(line)), len(lines))
    head = lines[:first_frame] or [""]
    name = next((m.group("name").split(".")[-1] for m in map(_ERROR_LINE.match, head) if m), None)
    if name is None:
        other = _OTHER_NAME.match(head[0])
        name = other.group("name") if other else None
    message = next((line.strip() for line in head if line.strip()), "")
    said = re.sub(r"^\w*Error: ", "", message)
    # Jest's expect() throws a plain Error; its message, or the matcher result beside it, tells it apart.
    if said.startswith("expect(") or any(isinstance(d, dict) and "matcherResult" in d for d in structured or []):
        name = "AssertionError"
    elif _MISSING_MODULE.search("\n".join(head)):
        name = "ModuleNotFoundError"
    location = None
    # Supertest puts the frames of the caller first, then this line, then where it threw.
    thrown = next((i for i, line in enumerate(lines) if i > first_frame and line.strip() == "----"), first_frame)
    for line in lines[thrown:]:
        m = _FRAME.match(line)
        # Like C code in a Python traceback, frames inside Node itself do not count.
        if m and not m.group("path").startswith(("node:", "internal/")) and "<anonymous>" not in m.group("path"):
            location = m.group("path").removeprefix("file://")
            break
    # Some assertion libraries, Supertest among them, throw a plain Error.
    if name == "Error" and location and _ASSERTION_LIBRARY.search(location):
        name = "AssertionError"
    return name, location, message


def workspace_path(path: str, workspace_dir: str) -> str:
    """A path from a report, relative to the workspace when it is inside it."""
    norm = path.replace("\\", "/").removeprefix("file://")
    for root in (CONTAINER_WORKDIR, os.path.abspath(workspace_dir), os.path.realpath(workspace_dir)):
        if norm.startswith(root.rstrip("/") + "/"):
            return norm[len(root.rstrip("/")) + 1:]
    return norm


def _strings(value: Any) -> List[str]:
    return [str(v) for v in value] if isinstance(value, list) else []


def parse_json_report(data: bytes, workspace_dir: str) -> TestReport:
    try:
        root = json.loads(data.decode("utf-8", "replace"))
        files = root["testResults"]
        if not isinstance(files, list) or not all(isinstance(f, dict) for f in files):
            raise TypeError("testResults")
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise JUnitReportError(f"The test report is not valid JSON results: {exc}") from exc
    report = TestReport()
    for entry in files:
        path = workspace_path(str(entry.get("name") or ""), workspace_dir)
        tests = [t for t in entry.get("assertionResults") or [] if isinstance(t, dict)]
        seen: Dict[str, int] = {}
        for test in tests:
            title = " > ".join([*_strings(test.get("ancestorTitles")), str(test.get("title") or "")])
            seen[title] = seen.get(title, 0) + 1
            status = test.get("status")
            case = TestCaseResult(test_id=f"{path}::{title}" + (f" ({seen[title]})" if seen[title] > 1 else ""), outcome=PASSED, file=path or None)
            if status == "failed":
                text = "\n".join(_strings(test.get("failureMessages")))
                case.exception_type, case.failure_location, case.message = failure_details(text, test.get("failureDetails"))
                case.details = _ANSI.sub("", text)[:4000]
                case.outcome = ERROR if test.get("cerberusHook") else FAILED
            elif status in ("pending", "skipped", "todo", "disabled"):
                case.outcome = SKIPPED
            elif status != "passed":
                case.outcome, case.message = ERROR, f"unknown test status {status!r}"
            report.cases.append(case)
        if entry.get("status") == "failed" and not any(t.get("status") == "failed" for t in tests):
            text = _ANSI.sub("", str(entry.get("message") or ""))
            kind, location, message = failure_details(text)
            report.cases.append(TestCaseResult(f"{path}::(file)", ERROR, message or "the test file failed to run", kind, location, text[:4000], path or None))
    return report


def parse_report(data: bytes, exit_code: int, workspace_dir: str) -> TestReport:
    """Results of a run. A runner that fails although no test did (an unhandled rejection, a failed global teardown) is
    recorded as an error of its own, so that it counts against a patch that causes it."""
    if len(data) > MAX_REPORT_BYTES:
        raise JUnitReportError(f"The test report exceeds {MAX_REPORT_BYTES} bytes.")
    if data.lstrip()[:1] == b"<":  # test.report or {junit_xml} in .cerberus.yml
        return parse_junit_xml(data)
    report = parse_json_report(data, workspace_dir)
    if exit_code != 0 and report.cases and not any(c.outcome in (FAILED, ERROR) for c in report.cases):
        report.cases.append(TestCaseResult("(test run)", ERROR, f"the test runner exited with {exit_code} although no test failed"))
    return report


def reporter_files(kind: str) -> Dict[str, str]:
    return {MOCHA: {MOCHA_REPORTER: _MOCHA_REPORTER_SOURCE}, NODE: {NODE_REPORTER: _NODE_REPORTER_SOURCE},
            KARMA: {KARMA_CONFIG: _KARMA_CONFIG_SOURCE},
            PLAYWRIGHT: {PLAYWRIGHT_REPORTER: _PLAYWRIGHT_REPORTER_SOURCE, PLAYWRIGHT_BROWSER: _PLAYWRIGHT_BROWSER_SOURCE}}.get(kind, {})
