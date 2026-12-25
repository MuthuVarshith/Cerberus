<div align="center">

# Cerberus

### Autonomous Patch Verification Gate

**Agents write patches. Cerberus decides whether a patch has earned a pull request.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[Demo](#demo) · [How It Works](#how-it-works) · [Results](#key-results) · [Security](#security-model) ·
[Live GitHub](#live-github-integration) · [Quick Start](#quick-start)

</div>

---

## What is Cerberus?

Cerberus is an independent verification gate for bug-fix patches. A patch may come from a human, a script, an AI
coding agent or any other automated process; Cerberus holds every one to the same standard and does not accept the
author's own test as sufficient evidence.

For each patch it independently verifies that:

- the bug actually reproduces on the unpatched code, for the reason the report describes;
- the patch fixes it;
- nothing that worked before now fails;
- the change stays within the allowed scope and does not rewrite the tests that judge it.

Every run ends in exactly one decision, with the reason and the evidence recorded: **`ADMITTED`**, **`REFUSED`** (with a
code naming the gate that stopped it) or **`ERROR`**.

## Why Cerberus?

A patch can make its own reproduction test pass and still be wrong.

Whoever writes a patch also chooses how to judge it. An AI coding agent picks the change, can add or edit the test,
runs only the test it cares about, and reports success — while an existing behaviour elsewhere quietly breaks. The same
is true of a hurried human. Neither case is malicious; the evidence is simply incomplete, and the reviewer inherits the
risk.

Cerberus is the independent layer between "the patch author says it works" and "a reviewer spends time on it". It
re-derives the evidence itself: it reproduces the bug, applies the patch in an isolated sandbox, re-runs the project's
own test suite against a recorded baseline, and measures what the patch actually changed.

## Key Results

| Evidence | Result |
| --- | --- |
| Real open-source repositories (sqlparse, boltons, more-itertools) | **11 / 11** expected verdicts |
| Correct fixes approved in the frozen benchmark | **7 / 7** — none wrongly rejected |
| Wrong patches approved, versus approving any patch whose own test passes | **65% → 36%** (13 of 20 → 4 of 11) |
| Automated test suite | **529** tests; the 13 that need Docker run in their own CI job |
| Live GitHub pull requests across two repositories | **7 / 7** expected ✅ / ❌ Check Runs |

<p align="center">
  <img src="docs/assets/01-overview.png" alt="Cerberus summary page: headline results and the three possible verdicts" width="860">
</p>

The benchmark deliberately includes *plausible-but-wrong* patches: fixes that pass every visible test, including the
reproduction test, but fail hidden specification tests the gate never sees. Four of those were admitted, and they are
reported rather than hidden. Passing visible tests is strong evidence, not proof of semantic correctness.

## Demo

<p align="center">
  <img src="docs/assets/cerberus-demo.gif" alt="Terminal recording: Cerberus admits a fix to a demo project, then checks four patches against the real sqlparse repository" width="476">
</p>

A real terminal session, sped up to 30 seconds. `python main.py --demo` takes a small project with a divide-by-zero
bug through every stage: the bug is reproduced (RED ×3), the existing tests are recorded as a baseline, the patch is
applied, the fix is confirmed (GREEN ×3), the regression and scope checks pass, and the patch is **ADMITTED**. The
session then checks four patches against the real sqlparse repository — the maintainers' fix is admitted, a fix that
breaks three existing tests is refused with **`REGRESSION`**, and the same fix with those tests edited to hide the damage
is refused with **`SCOPE_VIOLATION`**.

The full recording of a live GitHub session (4 min 18 s) is in
[`docs/video/`](docs/video/cerberus-github-app-full-demo.mp4).

## How It Works

```text
  bug report + reproduction test              patch (human · script · AI coding agent · model)
                 │                                         │
                 ▼                                         ▼
 ┌─────────────────────────────────────────────────────────────────────────┐
 │  TRIAGE → SETUP → RED ×3 → BASELINE → LOCALIZATION → PATCH → GREEN ×3   │
 │        → REGRESSION → SCOPE → ADMISSION                                 │
 │                                                                         │
 │  SETUP is the only networked phase (dependency installation).           │
 │  Everything after it runs offline inside a Docker container.            │
 └─────────────────────────────────────────────────────────────────────────┘
                 │
                 ▼
    ADMITTED · REFUSED (code) · ERROR       evidence: artifacts/<run_id>/run.json
```

Every run writes an auditable evidence file: the base commit, the reproduction test and its output, per-attempt patch
history, the sandbox used, and the gate-by-gate decision. Test outcomes come only from JUnit XML — a result that cannot
be read is a refusal, never a pass.

<p align="center">
  <img src="docs/assets/02-pipeline-and-run.png" alt="The pipeline stages alongside the terminal output of a real admitted run" width="860">
</p>

### Cerberus 2.0: repair agent, retrieval, GitHub workflow

```mermaid
flowchart LR
    subgraph gh["GitHub App (github/, FastAPI)"]
        issue["Issue: /cerberus fix"] --> hook["Webhook<br/>HMAC verified · write access checked"]
        approve["/cerberus approve<br/>(human)"]
    end

    hook --> orch

    subgraph agentbox["Repair agent (repair/)"]
        orch["Orchestrator<br/>loop (default) · LangGraph + checkpointer"]
        agent["Tool-calling model<br/>Anthropic · Gemini · OpenRouter · OpenAI-compatible"]
        tools["Sandboxed tools<br/>search · read · symbols · tests<br/>git diff · edit · apply patch"]
        retrieve["retrieve_code (opt-in)<br/>Tree-sitter chunks · BM25 · fastembed + Qdrant<br/>RRF hybrid · cross-encoder rerank"]
        orch --> agent
        agent <--> tools
        agent <--> retrieve
    end

    agent -- "workspace diff" --> gate

    subgraph gatebox["Cerberus gate (unchanged)"]
        gate["RED ×3 → BASELINE → GREEN ×3<br/>→ REGRESSION → SCOPE → ADMISSION"]
    end

    gate -- "REFUSED + structured feedback<br/>(bounded retries)" --> agent
    gate -- "ADMITTED + run.json" --> approve
    approve --> pr["Draft PR<br/>(never merged by Cerberus)"]

    tools -. "repository code runs only here" .-> sandbox[("Docker sandbox<br/>offline · no capabilities<br/>CPU / memory / PID limits")]
    gate -.-> sandbox
    agent -. "redacted traces" .-> langfuse[("Langfuse")]
```

The agent proposes; the unchanged gate decides. Every submission is an ordinary gate run, and the agent
cannot edit tests, verification files or its own verdict. The issue → run → approval → PR flow is described in
[`docs/phase-4-github.md`](docs/phase-4-github.md) and the opt-in LangGraph orchestrator in
[`docs/phase-3-langgraph.md`](docs/phase-3-langgraph.md). The orchestrator fixed the same 12 of 12 tasks as the default loop
with more model calls ([comparison](docs/evaluation-local-model.md)); no real-model result is recorded for the GitHub flow yet.
The PR-verification App (`/cerberus verify`) is live today.

**Features**

- Verification gate with six gates, a Docker sandbox and an auditable `run.json` per run.
- Repair agent behind a frozen interface, `repair.interface.run_repair(task, config) -> RepairResult`;
  budgets for attempts, tool calls, tokens, cost and time.
- Providers: Anthropic, Gemini (Google AI Studio, free tier), OpenRouter (`:free` models), any
  OpenAI-compatible HTTPS endpoint.
- Code retrieval (Phase 2): Tree-sitter chunking, in-house BM25, fastembed + Qdrant vectors, RRF hybrid,
  cross-encoder rerank, exposed as the `retrieve_code` tool (off by default).
- Langfuse tracing with secret redaction; no prompts or file contents are sent.
- GitHub App: Check Runs on PRs; issue-triggered repair with human approval, readiness and metrics endpoints.
- Context tools: file dependencies, and earlier repairs of the same repository (opt-in).
- Slack messages, bugs read from Jira, and an MCP server that lets another coding agent call the gate
  ([`docs/integrations.md`](docs/integrations.md)). Monitoring alerts become incidents with triage, a GitHub issue,
  a repair and a report ([`docs/incident-commander.md`](docs/incident-commander.md)). Production crash logs and changes across
  several repositories as input ([`docs/incidents-and-multi-repo.md`](docs/incidents-and-multi-repo.md)).
  Roadmap status: [`docs/roadmap.md`](docs/roadmap.md).
- Evaluation: 12-task agent evaluation, a 120-instance SWE-bench Verified localization benchmark with
  paired significance tests, and a SWE-bench Verified end-to-end harness (no resolved rate measured yet).

### Cerberus 2.0 results

| Measurement | Result | Source |
| --- | --- | --- |
| Phase 1: real-model repairs (12 tasks; 10 with a valid result) | **10 of 10 admitted**, all passing hidden tests (0 false admissions); models `gemini-3.8-flash`, `poolside/laguna-s-2.1:free`; cost $0 | [`docs/phase1-results.md`](docs/phase1-results.md) |
| Same 12 tasks with a local open model, `gpt-oss-20b` | **12 of 12 fixed** in the second run, 11 of 12 in the first; every admitted patch passes the hidden tests (no false admission observed in 12, 95% interval up to 26%); cost $0 | [`docs/evaluation-local-model.md`](docs/evaluation-local-model.md) |
| 18 real bugs fixed upstream in 2026, `gpt-oss-20b` | **5 of 18 admitted** (95% interval 10% to 53%), all passing the hidden upstream tests; **1 of the 5 is a false admission** found by reading the patches; 11 runs stopped at the token limit; cost $0 | [`docs/evaluation-local-model.md`](docs/evaluation-local-model.md#real-bugs-18-fixes-made-upstream-in-2026) |
| Phase 2: localization Recall@10, 120 SWE-bench Verified instances | **0.487** (Phase 1 localizer) → **0.864** (BM25, sum of top-3 chunks) | [`phase2_report.md`](autonomous-pr-fixer/evaluation/phase2_report.md) |
| Paired test, BM25 sum-of-top-3 vs Phase 1 (hit@10, exact McNemar) | 6 / 50 discordant, **p ≈ 1e-9** | `significance.py` on the committed result files (command below) |
| 40-instance subset, Recall@10 (bge-small) | vector 0.912 · hybrid 0.963 | [`results/sub40-*.md`](autonomous-pr-fixer/evaluation/localization/results/) |
| `bm25` retrieval, LangGraph and the defaults on the 12 tasks | 12 of 12 fixed each way; retrieval was never called, the graph made more model calls | [`docs/evaluation-local-model.md`](docs/evaluation-local-model.md#with-and-without-bm25-retrieval-and-the-graph) |
| SWE-bench Verified resolved rate | not yet measured | |

Sum-of-top-3 aggregation was chosen after seeing the 120 results (post hoc) and then frozen for every
other retriever; the subset numbers are not directly comparable with the 120-instance ones.

## Verification Gates

| Gate | What it verifies |
| --- | --- |
| **RED** | The bug reproduces on the unpatched code for the correct reason — an assertion, an exception named in the report, or an exception raised in repository code — identically in 3 runs. Import, syntax and collection errors never count. |
| **BASELINE** | The repository's own test suite is run on the unpatched commit and every result is recorded by test ID. |
| **GREEN** | The original reproduction test passes with the patch in 3 of 3 runs, and its content is unchanged (SHA-256 checked). |
| **REGRESSION** | No test that passed at baseline newly fails, errors or stops running. Failures that already existed are reported, not blamed on the patch; suspected regressions are re-checked on the base code to separate flaky tests. |
| **SCOPE** | Every changed file is inside the allowed scope and within size limits (3 files / 200 lines by default), and no existing test line is changed. Adding tests is allowed; rewriting the tests that judge the patch is not. Each changed file is also left out in turn: if the bug stays fixed and nothing breaks without it, the patch is refused. |
| **ADMISSION** | All of the above hold and the patch makes a meaningful change against the base commit. |

<p align="center">
  <img src="docs/assets/05-refusal-codes.png" alt="Table of refusal codes and the meaning of each" width="860">
</p>

Each refusal carries a code that names the gate and the reason, so the patch author knows exactly what to fix.

### How well the gates work: benchmark

<p align="center">
  <img src="docs/assets/03-benchmark.png" alt="Benchmark table comparing Cerberus with approving any patch whose own test passes" width="860">
</p>

The benchmark measures one question: *does the gate refuse patches that should not become pull requests, compared with
approving any patch whose own test passes?* It uses 24 seeded cases — correct fixes, plausible-but-wrong fixes,
regressions, scope leaks, test weakening, non-reproducible issues and invalid reproduction tests — frozen by a SHA-256
manifest and scored by hidden tests that neither side sees. Cerberus approved all 7 correct fixes and cut wrong
approvals from 13 to 4; every wrong patch that the visible tests could expose was refused. Full report:
[`benchmark/reports/v1-docker.md`](autonomous-pr-fixer/benchmark/reports/v1-docker.md).

### Validation on real open-source repositories

<p align="center">
  <img src="docs/assets/04-external-repositories.png" alt="Verdicts on real bugs in sqlparse, boltons and more-itertools" width="860">
</p>

Three real bugs in projects Cerberus was not written against, each pinned to its upstream fix commit and judged by the
project's own test suite (492, 445 and 679 tests). All 11 runs — maintainer fixes, unmodified upstream commits and
deliberately wrong variants — ended in the expected verdict. Full report:
[`evaluation/external/report.md`](autonomous-pr-fixer/evaluation/external/report.md).

## Real-World Example

**sqlparse, upstream fix [`f66d12c`](https://github.com/andialbrecht/sqlparse/commit/f66d12c245412f28c58f045b646eb53c0e691b8b).**
For the SQL name `db.schema.tbl.col`, `Identifier.get_real_name()` returned `schema` instead of `col`.

1. **RED** — the reproduction test fails on the original code in 3 of 3 runs with an `AssertionError`.
2. **BASELINE** — all 492 sqlparse tests are run and recorded.
3. **GREEN** — with the maintainers' fix, the unchanged test passes in 3 of 3 runs.
4. **REGRESSION** — the 492 tests again: none newly failing.
5. **SCOPE** — one file changed, one function: `NameAliasMixin.get_real_name`.
6. **ADMITTED**, with the evidence recorded in `run.json`.

A second patch for the same bug also returned `col` — it passed RED and GREEN, so a check of its own test alone would
have approved it. It also changed how bracketed names such as `[foo bar]` are reported. The regression gate refused it,
naming the three existing sqlparse tests it broke. That is the failure mode Cerberus exists to catch.

## Security Model

Cerberus runs code from the repository under test, so the sandbox matters as much as the gates.

<p align="center">
  <img src="docs/assets/06-security-model.png" alt="Summary of the sandbox isolation and credential protections" width="860">
</p>

- **Docker isolation.** Verification runs in a container, never on the host, unless a developer explicitly opts in
  with `--unsafe-local-sandbox` for trusted local fixtures (which can never publish).
- **Network disabled during verification.** Dependencies install in a separate setup container that is committed to an
  image; every later step runs with `--network none`.
- **Least privilege.** All Linux capabilities dropped, `no-new-privileges`, and memory, CPU and process-count limits.
- **Bounded execution.** Each command runs under a kill timeout inside the container; processes left behind are killed
  after every command; a container orphaned by a killed host process stops and removes itself.
- **Fails closed.** If Docker, the daemon or the sandbox image is unavailable, the run ends in `ERROR` — there is no
  silent fallback to the host.
- **Credential isolation.** Containers receive a fixed four-variable environment; the GitHub token never enters the
  sandbox, the command line or a remote URL.
- **Symlink-safe host access.** The host never follows a symlink inside the workspace, so a link planted by repository
  content cannot redirect a harness read or write elsewhere.
- **No merging.** Cerberus reports a Check Run or opens a draft pull request; merging stays with a person.

These properties are asserted from inside real containers by
[`tests/test_docker_integration.py`](autonomous-pr-fixer/tests/test_docker_integration.py).

## Live GitHub Integration

Cerberus runs as a GitHub App. A reviewer asks for a check on a pull request and receives the verdict as a GitHub Check
Run, with the full evidence attached:

```text
pull request ─► comment "/cerberus verify" ─► GitHub webhook ─► Cerberus (signature verified)
            ─► verification in Docker ─► Check Run on the pull request: ADMITTED ✅ / REFUSED ❌
```

Only users with write access can trigger a check, bot events are ignored, and every delivery is signature-checked.

**1 — Triggering a check.** The reviewer comments `/cerberus verify`; about a minute later the commit carries the
verdict.

<p align="center">
  <img src="docs/assets/07-github-pr-trigger.png" alt="Two pull requests with a /cerberus verify comment: the commit on the first shows a green tick, the commit on the second a red cross" width="860">
</p>

**2 — An admitted patch.** The Check Run is the evidence report: gate results, the reproduction test and the exact diff
that was verified.

<p align="center">
  <img src="docs/assets/08-github-check-admitted.png" alt="GitHub Checks tab: Admitted, every verification gate passed, with the gate table, reproduction test and verified diff" width="860">
</p>

**3 — A refused patch.** A careless fix passes RED and GREEN but breaks an existing test; the refusal names it.

<p align="center">
  <img src="docs/assets/09-github-check-refused.png" alt="GitHub Checks tab: Refused at REGRESSION, naming the existing test that now fails" width="860">
</p>

**4 — Why it failed, as it happens.** On [VoteVault](https://github.com/MuthuVarshith/VoteVault-), a Flask voting
app, a pull request fixed a crashing CSV export and also deleted the admin check in front of it. The terminal shows the
regression gate catching the security hole live.

<p align="center">
  <img src="docs/assets/10-live-terminal-regression.png" alt="Split screen: the terminal shows Cerberus refusing a pull request with REGRESSION, naming test_export_votes_requires_admin, next to GitHub" width="860">
</p>

**5 — The reviewer's evidence.** The same refusal on GitHub: `test_export_votes_requires_admin` now fails, and the
verified diff shows the deleted lines.

<p align="center">
  <img src="docs/assets/12-votevault-check-regression.png" alt="GitHub Checks tab for VoteVault pull request #3: Refused at REGRESSION, with the deleted admin check visible in the diff" width="860">
</p>

**6 — A second integrity case.** A pull request that changed a calculation and then edited an existing test to match is
refused with `SCOPE_VIOLATION`.

<p align="center">
  <img src="docs/assets/11-live-terminal-scope-violation.png" alt="Split screen: the terminal shows Cerberus refusing a pull request with SCOPE_VIOLATION because an existing test was edited" width="860">
</p>

| Repository | Pull request | Verdict |
| --- | --- | --- |
| test-repository | [#1](https://github.com/MuthuVarshith/test-repository/pull/1) correct off-by-one fix | ✅ Admitted |
| test-repository | [#2](https://github.com/MuthuVarshith/test-repository/pull/2) discounts every order | ❌ `REGRESSION` |
| VoteVault | [#2](https://github.com/MuthuVarshith/VoteVault-/pull/2) fix the CSV export crash | ✅ Admitted |
| VoteVault | [#3](https://github.com/MuthuVarshith/VoteVault-/pull/3) fix the crash, delete the admin check | ❌ `REGRESSION` |
| VoteVault | [#4](https://github.com/MuthuVarshith/VoteVault-/pull/4) guard `calculate_rate` against zero | ✅ Admitted |
| VoteVault | [#5](https://github.com/MuthuVarshith/VoteVault-/pull/5) swallow the error, return `None` | ❌ `GREEN_NOT_REACHED` |
| VoteVault | [#6](https://github.com/MuthuVarshith/VoteVault-/pull/6) change the maths, edit an existing test | ❌ `SCOPE_VIOLATION` |

<p align="center">
  <img src="docs/assets/cerberus-github-live-demo.gif" alt="Time-lapse of the VoteVault session: the terminal streams each check while GitHub shows the results" width="860">
</p>

The VoteVault session in 30 seconds. Full recording:
[`docs/video/cerberus-github-app-full-demo.mp4`](docs/video/cerberus-github-app-full-demo.mp4).

## Quick Start

Requirements: Python 3.11+, Git and Docker.

```bash
cd autonomous-pr-fixer
python -m pip install -r requirements.lock      # exact versions; or: pip install -e ".[retrieval,langgraph,dev]"
docker build -t cerberus-sandbox:py3.11 sandbox/
docker build -t cerberus-sandbox:node22 -f sandbox/node.Dockerfile sandbox/   # only for JavaScript/TypeScript projects
docker build -t cerberus-sandbox:node22-browser -f sandbox/browser.Dockerfile sandbox/   # only for front-end tests in a real browser
docker build -t cerberus-sandbox:java21 -f sandbox/java.Dockerfile sandbox/      # only for Java projects
docker build -t cerberus-sandbox:dotnet10 -f sandbox/dotnet.Dockerfile sandbox/  # only for C# projects
cp .env.example .env                            # agent keys; free tiers: Gemini (AI Studio), OpenRouter :free
python main.py --demo
```

Dependencies are declared in [`pyproject.toml`](autonomous-pr-fixer/pyproject.toml) (extras `retrieval`,
`langgraph`, `swebench`, `dev`); `requirements.lock` pins the full closure and is produced by
[`tools/lock_from_env.py`](tools/lock_from_env.py) (pip-compile/uv were not available offline). CI
([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs ruff, mypy, an import smoke test and pytest on
Python 3.11 and 3.12; Docker tests skip there.

**Cerberus 2.0 commands** (from `autonomous-pr-fixer/`):

```bash
python main.py agent run --repo ../target --issue "..." --repro-test test_reproduce.py [--retrieval bm25]
python main.py agent evaluate --limit 12 --experiment-id my-run
python main.py agent demo
python evaluation/localization/run.py --help                     # localization benchmark
python evaluation/localization/significance.py \
    evaluation/localization/results/phase1-baseline.json evaluation/localization/results/bm25-sum3.json
```

Live runs: [`docs/how-to-run-live.md`](docs/how-to-run-live.md). SWE-bench end to end:
[`docs/how-to-run-swebench.md`](docs/how-to-run-swebench.md). Issue → approval → PR with the App:
[`docs/phase-4-github.md`](docs/phase-4-github.md). Security: [`docs/security.md`](docs/security.md).

Run the test suite, and the real-repository check from the demo:

```bash
python -m pytest -q
python evaluation/external_repos.py --only sqlparse-332
```

## Verify a Patch

All commands run from `autonomous-pr-fixer/`. Each run uses exactly one patch source; the gates treat them all the same.

**A — A diff file**

```bash
python main.py --repo /path/to/repo \
  --issue 42 --title "parse_date fails on leap years" \
  --body "parse_date('2024-02-29') raises ValueError at dates/parse.py:18" \
  --repro-test path/to/test_reproduce.py \
  --patch path/to/fix.diff
```

**B — An existing branch or pull request**

```bash
python main.py --repo /path/to/repo \
  --title "parse_date fails on leap years" --body "..." \
  --repro-test path/to/test_reproduce.py \
  --base main --head fix-branch
```

The workspace is the `--base` commit and the candidate is `git diff base head`. New tests — including tests appended to
an existing test file — are allowed; changing or deleting existing test lines is refused.

**C — An external coding agent**

```bash
python main.py --repo /path/to/repo --title "..." --body "..." \
  --repro-test path/to/test_reproduce.py --agent-command "your-agent --flags"
```

The agent runs in a throwaway copy of the base commit; the prompt is sent on stdin, and `{prompt_file}` and `{workdir}`
are substituted in the command. Cerberus captures the edits the agent leaves behind as a diff and judges it like any
other patch. A preset for Claude Code (2.1.248 or later) is available as `--agent claude-code`; it has file tools only,
with no shell, and ignores the target repository's own Claude Code hooks, settings and MCP servers,
so the agent cannot run the tests that judge it.

**D — A model-generated patch (optional)**

```bash
python main.py --repo /path/to/repo --title "..." --body "..." \
  --repro-test path/to/test_reproduce.py --use-llm
```

Requires a provider API key (see [Configuration](#configuration)). Billed models are refused unless
`CERBERUS_FREE_MODELS_ONLY=0`; for the Gemini free tier set `CERBERUS_MODEL=gemini/<model>`. `--use-llm-repro` also generates the reproduction
test. Model output is held to the same gates. Without a key, the run is refused rather than silently skipped.

**E — The built-in repair agent (Cerberus 2.0, Phase 1)**

```bash
python main.py agent run --repo /path/to/repo --issue "parse_date fails on leap years"   --body "..." --repro-test path/to/test_reproduce.py
python main.py agent demo     # scripted negative path: bad patch refused (REGRESSION), feedback, fix admitted
```

One tool-using model inspects the repository through sandboxed tools (search, read, symbols, tests, git diff, edit)
and submits its workspace diff; every submission is judged by the unchanged gate, and any refusal — GREEN, REGRESSION,
SCOPE — goes back to the model as structured feedback for a bounded number of retries. The agent cannot edit tests or
admit its own patch. Phase 1 real-model results: 10 of 10 valid tasks admitted. See [`docs/cerberus-agent.md`](docs/cerberus-agent.md)
and [`docs/phase1-results.md`](docs/phase1-results.md).

## Configuration

<details>
<summary><b>Per-repository policy: <code>.cerberus.yml</code></b></summary>

Optional, at the repository root, and read from the **base** commit before any repository code runs. A patch that edits
it is refused; unknown keys or invalid values end the run in `ERROR`.

```yaml
version: 1
language: python                        # or javascript, java, csharp; detected when absent
setup:                                  # replaces the detected install commands (networked setup phase)
  - python -m pip install -e ".[test]"
test:
  command: python -m pytest -q          # pytest commands get --junitxml appended
  # command: tox -e py311 -- --junitxml={junit_xml}   # or use the placeholder
  # report: build/junit.xml                            # or read a report the command writes itself
  exclude:                              # JUnit test IDs (fnmatch) ignored by baseline and regression
    - "tests.test_network::*"
scope:
  allowed_paths: ["src/*"]              # fnmatch globs; default is the package of the localized file
  max_files: 3
  max_lines: 200
  allow_test_modifications: false
  allow_unneeded_changes: false         # refuse changed files the fix works without
budgets:
  patch_attempts: 5                     # 1–20
  red_runs: 3                           # 1–10
  green_runs: 3                         # 1–10
  command_timeout_seconds: 600          # 10–7200
```

For Python the regression gate accepts any test runner that writes JUnit XML; RED and GREEN require pytest. The other
languages use the test runners named in their guides: [JavaScript](docs/javascript.md), [Java](docs/java.md),
[C#](docs/csharp.md).

</details>

<details>
<summary><b>Environment variables</b></summary>

The gate CLI and the GitHub App read these from the process environment. The repair agent (`python main.py agent …`
and issue-triggered repairs) also loads `autonomous-pr-fixer/.env`, without overriding variables already set. See
[`.env.example`](autonomous-pr-fixer/.env.example).

| Variable | Purpose |
| --- | --- |
| `CERBERUS_SANDBOX`, `CERBERUS_SANDBOX_IMAGE` | `docker` (default) or `host-unsafe`; sandbox image name |
| `CERBERUS_SANDBOX_IMAGE_JAVASCRIPT` | Image for JavaScript/TypeScript projects (default `cerberus-sandbox:node22`, or `cerberus-sandbox:node22-browser` for tests that need a browser) |
| `CERBERUS_SANDBOX_IMAGE_JAVA`, `CERBERUS_SANDBOX_IMAGE_CSHARP` | Images for Java and C# projects (default `cerberus-sandbox:java21` and `cerberus-sandbox:dotnet10`) |
| `CERBERUS_SANDBOX_MAX_LIFETIME_SECONDS` | Container self-removal deadline (default 14400) |
| `SANDBOX_TIMEOUT_SECONDS` | Default per-command timeout (default 60) |
| `PATCH_MAX_ATTEMPTS`, `PATCH_MAX_LINES_CHANGED` | Patch-loop budget (defaults 5 and 200) |
| `RUN_ARTIFACTS_DIR` | Where `run.json` files are written (default `artifacts`) |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `CERBERUS_MODEL` | Optional model access |
| `CERBERUS_FREE_MODELS_ONLY` | Billed models are refused unless this is `0` |
| `CERBERUS_USE_LLM`, `CERBERUS_USE_LLM_REPRO` | Enable model patch / reproduction generation |
| `GITHUB_WEBHOOK_SECRET`, `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY` / `GITHUB_APP_PRIVATE_KEY_PATH` | GitHub App identity |
| `CERBERUS_DATA_DIR`, `CERBERUS_MAX_RUNS_PER_HOUR`, `CERBERUS_RUN_TIMEOUT_SECONDS` | GitHub App state and limits |
| `CERBERUS_REPAIR_PATCH_SOURCE`, `CERBERUS_PUBLISH_REPAIRS` | `/cerberus repair` patch source; whether to open draft PRs |
| `GITHUB_TOKEN`, `GITHUB_REPO_SLUG`, `GITHUB_BASE_BRANCH` | Publishing from the CLI without the App |
| `LOG_LEVEL` | Log verbosity |

</details>

## GitHub App Setup

Cerberus runs as a GitHub App that you register under your own account and run on your own machine or server.

**Repository requirements.** Python code with a pytest suite (or a [JavaScript/TypeScript](docs/javascript.md),
[Java](docs/java.md) or [C#](docs/csharp.md) project) that passes on the base branch and runs offline (no
database, network or API keys during tests); dependencies installable with pip (`requirements.txt`, `pyproject.toml`
or `setup.py`, or a `.cerberus.yml` `setup:` list); and a pull request that adds **exactly one new test file** that fails
before the fix and passes after it. The pull request description (or a linked `Fixes #N` issue) should name the
function involved — the RED gate checks that the test exercises what the report describes. A pull request that only
appends its test to an existing test file is refused by the App with guidance; the CLI can verify it with
`--base/--head --repro-test`.

1. **Create the App** — GitHub → Settings → Developer settings → GitHub Apps → **New GitHub App**.
2. **Webhook URL** — your server's `https://…/webhook`, or a [smee.io](https://smee.io/new) channel when running on a
   laptop.
3. **Webhook secret** — a long random string. Cerberus rejects every delivery whose signature does not match it.
4. **Repository permissions** — **Checks:** Read & write · **Issues:** Read & write · **Contents:** Read-only ·
   **Pull requests:** Read-only · **Metadata:** Read-only (automatic). Everything else: *No access*. (`/cerberus repair`
   with draft-PR publishing additionally needs Contents and Pull requests set to Read & write.)
5. **Subscribe to events** — **Issue comment** and **Pull request**, plus **Issues** for the `cerberus-fix` label.
6. **Install the App** — generate a private key (keep the `.pem` private), then **Install App** → **Only select
   repositories**.

   <p align="center">
     <img src="docs/assets/13-github-app-installation.png" alt="GitHub App installation page: read access to code, metadata and pull requests; read and write access to checks and issues; two selected repositories" width="560">
   </p>

7. **Start Cerberus** — with Docker running and the sandbox image built:

   ```bash
   export GITHUB_APP_ID=123456
   export GITHUB_APP_PRIVATE_KEY_PATH=/path/to/your-app.private-key.pem
   read -rs GITHUB_WEBHOOK_SECRET && export GITHUB_WEBHOOK_SECRET
   python tools/github-app/smee_forward.py https://smee.io/YOUR-CHANNEL http://127.0.0.1:8000/webhook &
   cd autonomous-pr-fixer && python -m uvicorn github.webhook_handler:app --host 127.0.0.1 --port 8000
   ```

   [`smee_forward.py`](tools/github-app/smee_forward.py) relays deliveries from smee.io without altering the signed body
   (on a server with a public HTTPS address, skip it). On Windows,
   [`start_cerberus_app.ps1`](tools/github-app/start_cerberus_app.ps1) does all of this in one command, prompts for the
   secret as hidden input, and streams each check's pipeline in the terminal.
8. **Trigger a check** — comment `/cerberus verify` on a pull request, or add a `cerberus` label (new commits on a
   labelled pull request are re-checked automatically).
9. **Read the Check Run** — the commit shows ✅ or ❌; **Details** opens the evidence. Each run's full output is also
   written to `autonomous-pr-fixer/.cerberus-app/work/<run_id>/cli.log`.

The service exposes only `GET /health` and `POST /webhook`, processes one run per repository at a time, caps runs per
hour, and applies a wall-clock timeout to every run.

## Deployment (AWS)

Infrastructure-as-code for running the GitHub App on AWS is in [`deploy/aws/`](deploy/aws/) — **written and
validated in CI, not applied** (no AWS resources exist for this project yet).

- **Terraform:** one EC2 instance (Amazon Linux 2023) running the FastAPI App under systemd plus Docker for the
  verification sandbox, an Elastic IP, a security group that accepts webhooks only from GitHub's published IP
  ranges, an IAM role limited to reading `/cerberus/*` secrets, IMDSv2 only, encrypted storage, no SSH
  (AWS Session Manager instead), optional HTTPS through Caddy when a domain is set.
- **Secrets:** AWS SSM Parameter Store (SecureString), loaded at boot; never in Terraform state or the repo.
- **CI/CD:** `.github/workflows/deploy-aws.yml` runs `terraform fmt`/`validate` on every change and a manual,
  approval-gated `plan`/`apply` using GitHub OIDC (no stored AWS keys).

```bash
cd deploy/aws/scripts && ./put-secrets.sh your-app.private-key.pem   # secrets -> SSM
cd ../terraform && terraform init && terraform apply                 # creates billable resources
terraform output webhook_url                                         # set in the GitHub App
terraform destroy                                                    # remove everything
```

Details, architecture diagram, security notes and the scaling path: [`docs/deploy-aws.md`](docs/deploy-aws.md).

## Project Structure

```text
autonomous-pr-fixer/
├── main.py         CLI and pipeline orchestration
├── agents/         reproduction (RED/GREEN), regression, patch loop, patch sources, repository setup
├── harness/        Docker sandbox, JUnit parsing, scope gate, admission controller, state machine, language packs
├── github/         GitHub App: authentication, webhook, run store, Check Runs, PR publishing
├── repair/         repair agent: tools, gate adapter, bounded loop, tracing, metrics, evaluation
├── integrations/   Slack, Jira and the MCP server (off until configured)
├── retrieval/      AST index and lexical search
├── sandbox/        Dockerfiles for the verification images
├── benchmark/      frozen instances, hidden tests, manifest, reports
├── evaluation/     benchmark runner and real-repository runner
├── examples/       demo project
└── tests/          automated tests, including real-Docker integration tests
docs/assets/        screenshots and recordings used in this README
tools/github-app/   smee.io relay and Windows launcher for running the App locally
site/               one-page visual summary
deploy/aws/         Terraform + scripts for an AWS EC2 deployment (not applied)
```

Built with Python, pytest, JUnit XML, Docker, Git, FastAPI, SQLite and the GitHub REST API.

## Documentation

| Document | Purpose |
| --- | --- |
| [`DEMO.md`](DEMO.md) | Demonstration and recording guide |
| [`INTERVIEW.md`](INTERVIEW.md) | Design decisions, explained question by question |
| [`PORTFOLIO.md`](PORTFOLIO.md) | Concise project summary |
| [`site/index.html`](site/index.html) | Visual one-page summary |
| [Benchmark report](autonomous-pr-fixer/benchmark/reports/v1-docker.md) | Detailed benchmark evidence |
| [External evaluation report](autonomous-pr-fixer/evaluation/external/report.md) | Real-repository validation |
| [`docs/video/`](docs/video/cerberus-github-app-full-demo.mp4) | Full recording of the live GitHub App session |
| [`CERBERUS_PROGRESS.md`](CERBERUS_PROGRESS.md) | Engineering history and test log |
| [`docs/cerberus-agent.md`](docs/cerberus-agent.md) | Repair agent (Phase 1): tools, security boundaries, metrics, evaluation |
| [`docs/phase1-results.md`](docs/phase1-results.md) | Phase 1 status and results |
| [`docs/phase-2-notes.md`](docs/phase-2-notes.md), [Phase 2 report](autonomous-pr-fixer/evaluation/phase2_report.md) | Code retrieval and the localization benchmark |
| [`docs/javascript.md`](docs/javascript.md) | JavaScript, TypeScript, HTML and CSS (React, Vue, Angular): what works, what does not, what was measured |
| [`docs/java.md`](docs/java.md), [`docs/csharp.md`](docs/csharp.md) | Java and C#: what works, what does not, what was measured |
| [`docs/security.md`](docs/security.md) | Threat model, sandbox, tool policy, secrets, GitHub App controls |
| [`docs/how-to-run-live.md`](docs/how-to-run-live.md), [`docs/how-to-run-swebench.md`](docs/how-to-run-swebench.md) | Live runs and SWE-bench end to end |
| [`docs/phase-4-github.md`](docs/phase-4-github.md) | Issue-triggered repair and human approval |
| [`docs/deploy-aws.md`](docs/deploy-aws.md) | AWS deployment (Terraform, SSM secrets, OIDC CI/CD) — not applied |
| [`docs/plan-changes.md`](docs/plan-changes.md) | Deviations from the 2.0 plan |

## Limitations

- Cerberus is research and engineering software for Python projects tested with pytest and, since December 2026, for
  JavaScript, TypeScript, HTML, CSS and Angular ([limits](docs/javascript.md#limits)), Java
  ([limits](docs/java.md#limits)) and C# ([limits](docs/csharp.md#limits)). Other languages are not supported.
- Passing visible tests does not prove semantic correctness. The frozen benchmark still contains four false admissions:
  plausible-but-wrong patches that pass every visible test.
- Benchmark and evaluation results are specific to the tested cases — 24 seeded instances and three external bugs chosen
  for fast test suites — and are not a statistical estimate for arbitrary projects.
- Docker validation was performed with Docker Desktop on Windows; the symlink defences are unit-tested on Linux, but a
  Linux or macOS host running the full sandbox has not been validated.
- GitHub App validation covers the documented live setup: a locally running service behind a smee.io relay, on two
  repositories. The App requires a pull request to add exactly one new test file.
- The built-in repair agent fixed 12 of 12 small tasks but only 5 of 18 real bugs, and one of those five patches also faked a
  version number (`docs/evaluation-local-model.md`). The gate now refuses that patch, but it checks whole files only: an unrelated
  edit inside a file the fix needs still passes. Read every admitted patch before merging it. The external coding-agent
  integration has not been run with a live agent.
- The AWS deployment is infrastructure-as-code only: it is validated in CI but has never been applied, so cloud
  behaviour and cost are not measured.
- A deliberately malicious repository could forge its own test results, because repository code runs in the same process
  as its test runner. Cerberus verifies patches to trusted-but-buggy repositories.

## Author

**Muthu Varshith**

GitHub: [github.com/MuthuVarshith](https://github.com/MuthuVarshith)<br>
Email: [muthuvarshith290@gmail.com](mailto:muthuvarshith290@gmail.com)

## License

Released under the [MIT License](LICENSE).
