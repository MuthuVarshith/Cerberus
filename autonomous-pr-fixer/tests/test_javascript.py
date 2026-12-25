"""The JavaScript/TypeScript language pack, without running anything: reading projects, reports and sources."""
from __future__ import annotations

import json
import os

import pytest

from tests import js_fixtures as fx
from github.issue_commands import extract_reproduction_test, reproduction_test_name, reproduction_test_problem
from harness.diff_utils import DiffUtils
from harness.junit import ERROR, FAILED, PASSED
from harness.languages import detect_language, js_runner, js_source
from harness.languages.javascript import JavaScriptPack
from harness.scope_gate import is_test_path, is_test_setup


def _write(root, files):
    for path, text in files.items():
        full = os.path.join(str(root), path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text if isinstance(text, str) else json.dumps(text))
    return str(root)


@pytest.mark.parametrize("command, scripts, kind", [
    ("npm test", {"test": "jest --coverage"}, "jest"),
    ("npm test", {"test": "react-scripts test"}, "jest"),
    ("yarn test", {"test": "vitest"}, "vitest"),
    ("pnpm run test:unit", {"test:unit": "cross-env NODE_ENV=test mocha 'test/**/*.js'"}, "mocha"),
    ("npm test", {"test": "npm run build && node --test dist/"}, "node:test"),
    ("npx vitest run", {}, "vitest"),
])
def test_the_runner_is_found_behind_npm_scripts(command, scripts, kind):
    assert js_runner.parse_test_command(command, scripts).kind == kind


def test_the_whole_suite_is_preferred_to_a_run_of_named_files():
    scripts = {"test": "TZ=UTC npm run test-tz && npm run test-tz && jest --coverage", "test-tz": "date && jest test/timezone.test"}
    found = js_runner.parse_test_command("npm test", scripts)
    assert found.files == [] and found.others == 2
    assert js_runner.parse_test_command("npm test", {"test": "TZ=UTC npm run unit", "unit": "mocha"}).env == ["TZ=UTC"]


@pytest.mark.parametrize("script", ["ava", "karma start", "cypress run", "ng build", "echo \"Error: no test specified\" && exit 1"])
def test_other_runners_are_refused_with_a_reason(tmp_path, script):
    pack = JavaScriptPack(_write(tmp_path, {"package.json": {"name": "x", "scripts": {"test": script}}}))
    plan = pack.setup_plan(None)
    assert pack.runner is None and plan.test_command == "" and "Jest, Vitest, Mocha" in plan.reason


@pytest.mark.parametrize("files, install", [
    ({"package-lock.json": "{}"}, "npm ci"),
    ({"pnpm-lock.yaml": ""}, "pnpm install --frozen-lockfile"),
    ({"yarn.lock": ""}, "yarn install --frozen-lockfile"),
    ({}, "npm install --no-package-lock"),
])
def test_the_lock_file_chooses_the_package_manager(tmp_path, files, install):
    manifest = {"name": "x", "scripts": {"test": "jest"}, "devDependencies": {"jest": "^30.0.0"}}
    plan = JavaScriptPack(_write(tmp_path, {"package.json": manifest, **files})).setup_plan(None)
    assert len(plan.install_commands) == 1 and install in plan.install_commands[0]


def test_language_detection(tmp_path):
    _write(tmp_path, {"package.json": {"name": "docs"}, "pyproject.toml": "", "a.py": "", "b.py": "", "site.js": ""})
    assert detect_language(str(tmp_path)) == "python"
    assert detect_language(str(tmp_path), "bug.test.ts") == "javascript"
    os.remove(tmp_path / "pyproject.toml")
    assert detect_language(str(tmp_path)) == "javascript"
    assert detect_language(str(tmp_path), "test_reproduce.py") == "python"


@pytest.mark.parametrize("hint, name", [("repro.test.js", "test/cerberus-reproduce.test.ts"), ("repro.test.tsx", "test/cerberus-reproduce.test.tsx")])
def test_the_reproduction_test_goes_beside_tests_that_import_alike(tmp_path, hint, name):
    project = fx.Project("vitest")
    pack = JavaScriptPack(_write(tmp_path, {**project.files, "a/b/c.test.ts": "it('x', () => {})", "a/b/d.test.ts": "it('x', () => {})"}))
    path = pack.reproduction_path(str(tmp_path), project.reproduction, hint)
    assert path == name
    assert pack.check_test_relevance(project.reproduction, str(tmp_path), fx.TITLE + fx.BODY, None, path) is None


def test_a_test_that_does_not_touch_the_repository_is_not_relevant(tmp_path):
    project = fx.Project("jest")
    pack = JavaScriptPack(_write(tmp_path, project.files))
    path = "test/cerberus-reproduce.test.js"
    assert "does not import" in pack.check_test_relevance("it('x', () => { expect(1).toBe(2); });", str(tmp_path), fx.TITLE, None, path)
    assert "does not exist" in pack.check_test_relevance("import { m } from './gone.js';\nit('x', () => m());", str(tmp_path), fx.TITLE, None, path)
    only_imported = "import { merge } from '../src/intervals.js';\nit('x', () => { expect(1).toBe(2); });"
    named = "`merge` is wrong"
    calls_total = "import { total } from '../src/intervals.js';\nit('x', () => { total([]); });"
    assert "named in the issue" in pack.check_test_relevance(calls_total, str(tmp_path), named, None, path)
    assert pack.check_test_relevance(calls_total, str(tmp_path), "It is wrong in src/intervals.js", None, path) is None
    assert "never calls" in pack.check_test_relevance(only_imported, str(tmp_path), "It is wrong", None, path)


def test_imports_of_the_repository_are_found(tmp_path):
    root = _write(tmp_path, {
        "package.json": {"name": "app", "main": "lib/app"}, "lib/app.js": "", "node_modules/left/index.js": "",
        "packages/core/package.json": {"name": "@app/core"}, "packages/core/src/index.ts": "", "packages/core/src/v4/index.ts": "",
        "packages/core/tsconfig.json": '{"compilerOptions": {"paths": {"~/*": ["./src/*"]}}, /* note */ }'})
    find = js_source.Resolver(root).resolve
    assert find("../..", "test/unit/a.test.js") == find("app", "test/a.test.js") == "lib/app.js"
    assert find("@app/core/v4", "packages/core/tests/a.test.ts") == find("~/v4", "packages/core/tests/a.test.ts") == "packages/core/src/v4/index.ts"
    assert find("left", "test/a.test.js") is None and find("../../../etc/passwd", "test/a.test.js") is None


def test_report_outcomes():
    def case(name, status, message=""):
        return {"ancestorTitles": ["a"], "title": name, "status": status, "failureMessages": [message] if message else []}

    report = {"testResults": [
        {"name": "/workspace/test/a.test.js", "status": "failed", "message": "", "assertionResults": [
            case("ok", "passed"), case("ok", "passed"),
            case("bad", "failed", "AssertionError: expected 1 to be 2\n    at f (/workspace/test/a.test.js:3:1)"),
            case("crash", "failed", "TypeError: x is not a function\n    at g (/workspace/src/a.js:7:2)")]},
        {"name": "/workspace/test/b.test.js", "status": "failed", "message": "Error: Cannot find module 'left-pad'", "assertionResults": []}]}
    cases = {c.test_id: c for c in js_runner.parse_report(json.dumps(report).encode(), 1, "/tmp/ws").cases}
    assert cases["test/a.test.js::a > ok"].outcome == PASSED and "test/a.test.js::a > ok (2)" in cases
    bad, crash, load = cases["test/a.test.js::a > bad"], cases["test/a.test.js::a > crash"], cases["test/b.test.js::(file)"]
    assert (bad.outcome, bad.exception_type) == (FAILED, "AssertionError")
    assert crash.exception_type == "TypeError" and crash.failure_location.endswith("src/a.js")
    assert (load.outcome, load.exception_type) == (ERROR, "ModuleNotFoundError")


@pytest.mark.parametrize("package, kind", [("supertest", "AssertionError"), ("superagent", "Error")])
def test_a_plain_error_from_an_assertion_library_is_an_assertion(package, kind):
    text = ('Error: expected "ETag" header field\n    at Context.<anonymous> (test/res.js:631:10)\n    at process.f (node:internal/timers:484:21)\n'
            f'----\n    at Test._assertHeader (node_modules/{package}/lib/test.js:224:47)\n    at Server.emit (node:events:519:28)')
    assert js_runner.failure_details(text)[0] == kind


def test_a_failing_exit_code_is_not_hidden_by_a_clean_report():
    report = {"testResults": [{"name": "/workspace/a.test.js", "status": "passed", "message": "", "assertionResults": [
        {"ancestorTitles": [], "title": "ok", "status": "passed", "failureMessages": []}]}]}
    assert [c.outcome for c in js_runner.parse_report(json.dumps(report).encode(), 1, "/tmp/ws").cases] == [PASSED, ERROR]


def test_changed_lines_map_to_functions(tmp_path):
    source = js_source.read_source("a.tsx", "export class Cart {\n  total(): number {\n    return 1;\n  }\n}\nexport const Row = () => <b>x</b>;\n")
    assert [d.qualified_name for d in source.definitions] == ["Cart", "Cart.total", "Row"]


@pytest.mark.parametrize("path, test, setup", [
    ("src/a.test.ts", True, False), ("src/__tests__/a.jsx", True, False), ("test/helpers.js", True, False),
    ("src/a.ts", False, False), ("jest.config.js", True, True), ("src/contest.js", False, False),
    ("__mocks__/axios.js", True, True),
])
def test_test_files_and_runner_configuration(path, test, setup):
    assert (is_test_path(path), is_test_setup(path)) == (test, setup)


def test_a_patch_cannot_touch_the_reproduction_test_or_installed_packages():
    for path in ("test/cerberus-reproduce.test.js", "node_modules/jest/index.js", "web/node_modules/a.js"):
        assert DiffUtils.forbidden_targets(f"--- a/{path}\n+++ b/{path}\n") == [path]
    assert DiffUtils.forbidden_targets("--- a/src/a.js\n+++ b/src/a.js\n") == []


def test_issue_with_a_typescript_test():
    body = "It breaks.\n```ts\nimport { a } from '../src/a';\nit('works', () => { a(); });\n```\n"
    assert "it('works'" in extract_reproduction_test(body) and reproduction_test_name(body) == "reproduce.test.ts"
    assert reproduction_test_problem(body) is None
    python_first = body + "```python\ndef test_a():\n    assert a()\n```\n"
    assert reproduction_test_name(python_first) == "test_reproduce.py"
    assert reproduction_test_problem("```js\nconst a = 1;\n```") is not None


def test_build_configuration_ranks_after_the_code(tmp_path):
    from agents.localization_agent import LocalizationAgent

    root = _write(tmp_path, {"package.json": {"name": "x"}, "rollup.config.mjs": "export function external(id) { return id; }\n",
                             "src/persist.js": "export function persist(external) { return external; }\n"})
    sandbox = type("Sandbox", (), {"workspace_dir": root, "language": JavaScriptPack(root)})()
    assert LocalizationAgent(sandbox).localize("persist drops external arguments", "").top_1_file == "src/persist.js"


@pytest.mark.parametrize("use, reason", [
    ("TestBed.createComponent(Cart)", None), ("TestBed.inject(Cart)", None), ("mount(Cart, { props: {} })", None),
    ("expect(Cart).toBeTruthy()", "never calls"),
])
def test_a_component_is_used_by_rendering_it(tmp_path, use, reason):
    pack = JavaScriptPack(_write(tmp_path, {"package.json": {"scripts": {"test": "vitest"}}, "src/cart.ts": "export class Cart {}\n"}))
    found = pack.check_test_relevance(f"import {{ Cart }} from './cart';\nit('x', () => {{ {use}; }});\n", str(tmp_path), "It is wrong", None, "src/x.test.ts")
    assert found is None if reason is None else reason in found


_ANGULAR = {"package.json": {"scripts": {"test": "ng test"}, "devDependencies": {"@angular/cli": "^20.0.0"}}}


@pytest.mark.parametrize("builder, options, kind", [
    ("@angular/build:unit-test", {}, js_runner.ANGULAR),
    ("@angular/build:unit-test", {"runner": "karma"}, js_runner.KARMA),
    ("@angular/build:karma", {}, js_runner.KARMA),
    ("@angular-devkit/build-angular:karma", {"karmaConfig": "karma.conf.js"}, js_runner.KARMA),
    ("@angular-builders/jest:run", {}, None),
])
def test_ng_test_starts_what_angular_json_says(tmp_path, builder, options, kind):
    projects = {"shop": {"architect": {"test": {"builder": builder, "options": options}}}}
    pack = JavaScriptPack(_write(tmp_path, {**_ANGULAR, "angular.json": {"projects": projects}}))
    assert (pack.runner.kind if pack.runner else None) == kind
    assert pack.image.endswith("-browser") == (kind == js_runner.KARMA)
    if kind:
        command = pack.runner.reporting_to("r.json", "src/a.spec.ts")
        assert "--include=src/a.spec.ts" in command and "--no-watch" in command
        assert ("karma.conf.js" in command) == bool(options.get("karmaConfig"))
        again = pack._parse(pack.setup_plan(None).test_command)
        assert again is not None and again.kind == kind


def test_one_project_of_an_angular_workspace(tmp_path):
    target = {"targets": {"test": {"builder": "@angular/build:unit-test"}}}
    pack = JavaScriptPack(_write(tmp_path, {**_ANGULAR, "angular.json": {"projects": {"shop": target, "admin": target}}}))
    assert str(pack.runner) == "ng test shop --no-watch" and "2 times" in pack.setup_plan(None).reason


def test_unit_tests_come_before_browser_tests(tmp_path):
    scripts = {"test:e2e": "playwright test", "test:unit": "vitest run"}
    files = {"package.json": {"scripts": scripts}, "e2e/a.spec.ts": "import { test } from '@playwright/test';\ntest('a', () => {});\n",
             "e2e/b.spec.ts": "import { test } from '@playwright/test';\ntest('b', () => {});\n", "src/a.test.ts": "it('a', () => {});\n", "src/a.ts": ""}
    unit = JavaScriptPack(_write(tmp_path, files))
    assert unit.runner.kind == js_runner.VITEST and unit.reproduction_path(str(tmp_path), "", "x.test.ts").startswith("src/")
    browser_test = "import { test, expect } from '@playwright/test';\ntest('x', async ({ page }) => { await page.goto('%s'); });\n"
    assert "npx playwright test" in unit.check_test_relevance(browser_test % "/", str(tmp_path), "", None, "e2e/x.spec.ts")
    both = JavaScriptPack(str(tmp_path), "npx playwright test --reporter=html --retries 2 --headed")
    assert both.runner.kind == js_runner.PLAYWRIGHT and both.runner.options == []
    assert both.reproduction_path(str(tmp_path), "", "x.spec.ts") == "e2e/cerberus-reproduce.spec.ts"
    assert both.check_test_relevance(browser_test % "/shop", str(tmp_path), "", None, "e2e/x.spec.ts") is None
    assert "page.goto" in both.check_test_relevance(browser_test % "https://example.com/", str(tmp_path), "", None, "e2e/x.spec.ts")


def test_only_the_browser_the_sandbox_has(tmp_path):
    config = "projects: [{ name: 'chromium' }, { name: 'webkit', use: devices['Desktop Safari'] }]"
    files = {"package.json": {"scripts": {"test": "playwright test"}}, "playwright.config.ts": config}
    assert JavaScriptPack(_write(tmp_path, files)).runner.options == ["--project=chromium"]
    assert JavaScriptPack(str(tmp_path), "npx playwright test --project=mobile").runner.options == ["--project=mobile"]


def test_styles_and_pages_are_source_files_but_do_not_decide_the_language(tmp_path):
    _write(tmp_path, {"package.json": {}, "pyproject.toml": "", "a.py": "", "x.html": "<p id=\"total\">1</p>\n", "y.css": "", "z.scss": ""})
    assert detect_language(str(tmp_path)) == "python"
    assert {"x.html", "y.css", "z.scss"} <= set(JavaScriptPack.source_files(str(tmp_path)))
    css = "/* a { */\n.menu {\n  &:hover { color: red; }\n  content: '}';\n}\n@media print {\n  .menu { display: none; }\n}\n"
    found = [(d.qualified_name, d.start, d.end) for d in js_source.read_source("a.scss", css).definitions]
    assert found == [(".menu", 2, 5), (".menu.&:hover", 3, 3), ("@media print", 6, 8), ("@media print..menu", 7, 7)]
    assert [(d.name, d.start) for d in js_source.read_source("x.html", "<div>\n<p id=\"total\">1</p>").definitions] == [("total", 2)]
    assert js_source.is_test_setup("karma.conf.js") and JavaScriptPack.is_build_file("angular.json")


def test_pages_styles_and_components_name_their_files(tmp_path):
    root = _write(tmp_path, {
        "package.json": "{}", "public/site.css": "a {}", "src/base.css": "a {}", "src/_colours.scss": "a {}", "src/cart.html": "<p></p>",
        "src/cart.css": "a {}", "src/main.js": "",
        "src/index.html": '<!-- <link href="old.css"> -->\n<link rel="stylesheet" href="/site.css?v=2">\n<link href="//cdn.example/x.css">\n<script type="module" src="main.js"></script>',
        "src/all.scss": '/* @import "old"; */\n@use "sass:math";\n@use "colours";\n@import url("base.css");\n',
        "src/cart.ts": "@Component({ templateUrl: './cart.html', styleUrls: ['cart.css'] })\nexport class Cart {}\n"})
    find = js_source.Resolver(root).resolve

    def links(path):
        with open(os.path.join(root, path), encoding="utf-8") as f:
            return [(i.line, find(i.source, path)) for i in js_source.read_source(path, f.read()).imports]

    assert links("src/index.html") == [(2, "public/site.css"), (4, "src/main.js")]
    assert links("src/all.scss") == [(3, "src/_colours.scss"), (4, "src/base.css")]
    assert links("src/cart.ts") == [(1, "src/cart.html"), (1, "src/cart.css")]
