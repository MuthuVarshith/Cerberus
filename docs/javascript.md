# JavaScript and TypeScript

The gate, the command line, the repair agent and the GitHub App work on JavaScript and TypeScript projects: Node back
ends and front-end code (React, Vue, Svelte) whose tests run in Node. The rules are the same as for Python: the
reproduction test must fail before the patch and pass after it, the rest of the suite must keep passing, and the patch
must stay in scope.

## Use it

```bash
docker build -t cerberus-sandbox:py3.11 sandbox/
docker build -t cerberus-sandbox:node22 -f sandbox/node.Dockerfile sandbox/
python main.py --repo ../shop --title "..." --body "..." --repro-test bug.test.ts --patch fix.diff
python main.py agent run --repo ../shop --issue "..." --repro-test bug.test.ts
```

- **Language.** The extension of the reproduction test decides. Without one, `package.json` means JavaScript, unless the
  repository is also a Python project with more Python files. `language:` in `.cerberus.yml` overrides both.
- **Test runner.** Read from the `test` scripts in `package.json`: Jest (also through `react-scripts`), Vitest, Mocha or
  `node --test`. If a script starts tests several times, the first run of the whole suite is used. `test.command` in
  `.cerberus.yml` overrides it, for example `npx vitest run --project unit`.
- **Install.** The lock file chooses npm, pnpm or yarn.
- **Where the test goes.** A JavaScript test imports files relative to its own place, so Cerberus puts it beside the
  existing tests as `cerberus-reproduce.test.ts` (or named like its neighbours). Git ignores it there and it never becomes
  part of a patch. If its imports fit no directory, say where it belongs with `--repro-path test/unit/bug.test.ts`.
- **In a GitHub issue,** use a ```` ```js ```` or ```` ```ts ```` block with an `it(...)` or `test(...)` call.

## What is different from Python

- Project facts (its directory and test command) are read once, before the patch, so a patch to `package.json` cannot
  change how it is judged. `package.json`, lock files and test-runner configuration are outside the default scope.
- The project's suite runs without the reproduction test, because one file that does not load can stop a whole Mocha run.
- If the runner exits with an error although no test failed, that counts as a failure.

## Limits

- Other runners (Ava, Tap, Tape, Jasmine, Karma, Playwright, Cypress, Bun, Deno) are refused with a message.
- Node 22 only. One package per run: a monorepo works if its root script tests all of it with one runner.
- Tests that need a browser, a database or the network fail, as they do for Python. How a page looks is not checked.
- Every test in the reproduction file must pass after the fix, so a file with a skipped test in it is refused. Pass
  only the tests that show the bug. The rule is the same for Python.
- Yarn Plug'n'Play, and packages that must be compiled during install, are untested.
- Video bugs, incidents, joint testing (`uses`), code retrieval, model-written reproduction tests (`--use-llm-repro`) and
  Jira issues still need Python tests.

## Measured

Not measured yet: how often a free model fixes JavaScript bugs, and how many wrong patches the gate lets through.
