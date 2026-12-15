# CERBERUS X — Phase 0 audit of `upgrade/final`

| | |
| --- | --- |
| Audited commit | `053e3811f07aefefe67562689bf7b0dc6c2161be` on `upgrade/final` [cmd 002]. Its subject is *"Keep shell scripts and Terraform files LF…"*; the brief called it "Cerberus 2.0". The tree is Cerberus 2.0 (`pyproject.toml` version `2.0.0`), but no commit has that title. `upgrade/final` is 77 commits ahead of `main` [cmd 004]. |
| Audit branch | `cerberus-x/phase0-audit`, cut from `053e381`. The only additions are under `docs/cerberus-x/`; no existing file was modified. |
| Environment | Claude Code cloud container: Linux 6.18 x86_64, 4 vCPU, 15 GiB RAM, 57 GB free disk; Python 3.12 venv (`python3.12 -m venv`); Docker Engine 29.9.3 (`dockerd` started by hand; seccomp `builtin`) [cmd 009, 011, 013, 041, 046]. |
| Date | 2026-12-14 |
| Command log | [`command-log.md`](command-log.md) lists every command with its real exit code. Raw output is in [`outputs/`](outputs/) (`outputs/NNN.txt` = `[cmd NNN]`). |
| Re-runnable artefacts | [`power_analysis.py`](power_analysis.py), [`cost_time_estimate.py`](cost_time_estimate.py), [`probes/test_phase0_probes.py`](probes/test_phase0_probes.py), [`probes/sandbox_probe.py`](probes/sandbox_probe.py) |

Verdict legend used throughout: **PASS** (checked and holds), **FAIL** (checked and does not
hold), **INCONCLUSIVE** (checked; the evidence cannot decide), **BLOCKED** (could not be checked
here; the reason is given).

---

## 0. Summary

1. **CI is red on `upgrade/final`.** GitHub Actions run `38180652979` for `053e381` failed on Python 3.11
   and 3.12 with `2 failed, 309 passed, 13 skipped` [cmd 033–035]. This audit reproduced the same
   result exactly [cmd 023]. The two failures are test-order pollution, not gate bugs: `repair/cli.py:213` sets the process-global
   `tempfile.tempdir` to `autonomous-pr-fixer/artifacts/tmp`, so later host-unsafe workspaces sit
   below `autonomous-pr-fixer/pytest.ini` and pytest prefixes their JUnit IDs. The same file passes alone
   (14 passed) [cmd 030]. `final-notes.md` presents CI as working.
2. **With Docker and the sandbox image, the gate's isolation claims hold.** All 13
   `tests/test_docker_integration.py` tests pass against a real engine [cmd 044]: no network,
   no host environment, empty capability sets, no-new-privs, memory/PID limits, kill timeout, process cleanup,
   symlink safety, and self-removing orphans. Full suite with the image: `2 failed, 322 passed, 0 skipped` [cmd 037].
3. **Security: the known gap is confirmed by test, and there are three more GitHub App issues of the same family.**
   (a) Pushes to a labelled same-repo PR run without a permission check (known gap), and
   (b) also bypass both rate limits. (c) A labelled or `/cerberus verify`'d PR runs *whatever head it has
   when the worker starts*, not the head the maintainer looked at. (d) `/cerberus fix` runs the
   reproduction test and issue text as they are *when the job executes*, and the issue's author (who needs no
   write access) can edit them. All four were reproduced by executed probes [cmd 045].
   Sandbox: the container runs as **uid 0 with a writable root filesystem**. 1 GB of container
   stdout drove the host process to **2877 MB RSS**, and workspace writes are **unbounded** on the host disk
   [cmd 047]. Deployment: the service user is in the **`docker` group** (root-equivalent), deploys
   install the **unpinned** `requirements.txt` from a **mutable branch**, and the CI `apply` uses **local
   Terraform state on an ephemeral runner**.
4. **Power (n = 25, α = 0.05 two-sided, 80 %).** k = 1 with exact McNemar detects only an absolute ACR gain of
   **+0.30 (no-loss best case) to +0.43 (independent arms)**. k = 3 with a sign-flip test on per-instance rates
   detects **+0.18 to +0.26**. With n = 20 eligible, +0.37…+0.49 (k = 1) and +0.21…+0.29 (k = 3) [cmd 042].
   Effects smaller than about +0.2 cannot be shown on this subset.
5. **Cost/time.** No `run.json`/`agent_run.json`/task-results file is committed, so requests per task and the
   input/output token split are **not measured on this branch** [cmd 008, 049]. On the documented free tier
   (50 requests/day, 15–40 requests/task), one baseline arm takes **7.5–25 days (k = 1)** and **22.5–75 days (k = 3)**.
   On a paid `claude-sonnet-5-5` key the code's per-task cap bounds an arm at **≤ $31.25 (k = 1) / ≤ $93.75 (k = 3)**
   (prices from the Anthropic pricing page [cmd 039]). A two-arm comparison doubles every figure.
6. **SWE-bench resolved number in this cloud environment: BLOCKED.** Linux, Docker and the `resource`
   module all work here [cmd 041]. But `huggingface.co` is denied by the session's network policy, so the dataset
   can't be fetched. Free disk is 57 GB against the scorer's `MIN_FREE_GB = 120` (`evaluation/swebench_e2e.py:41`).
   Docker Hub answered one pull with 429 [cmd 026].
   Smallest milestone: §6.

---

## 1. Tests, lint, types (Task 1)

Dependencies: `requirements.lock` installs cleanly on Linux / Python 3.12 (exit 0, incl. ruff 0.16.10,
mypy 2.4.0) [cmd 014]. `pyproject.toml` was not needed. The lock was generated on Windows / Python 3.13
(header of `requirements.lock`); pip resolved the Linux wheels without error.

| Check | Command (from `autonomous-pr-fixer/`) | Result | Source |
| --- | --- | --- | --- |
| Ruff, CI scope | `ruff check repair/retrieval evaluation/localization tests/test_retrieval_phase2.py tests/test_retrieve_tool.py` | **PASS** — "All checks passed!" | [cmd 016] |
| Mypy, CI scope | `mypy repair/retrieval evaluation/localization` | **PASS** — "no issues found in 21 source files" | [cmd 017] |
| Import smoke (CI step) | `python -c "import github.app_service, repair.interface, main"` | **PASS** (exit 0) | [cmd 018] |
| Ruff, whole package | `ruff check . --statistics` | **FAIL** — 1469 errors (569 UP006, 333 UP045, 271 E501, 151 UP035, 39 I001, 33 F401, …; 1040 auto-fixable). Same count as the Windows observation | [cmd 019, 020] |
| Mypy, whole package | `mypy agents harness github repair retrieval evaluation main.py` (with `mypy.ini`) | **FAIL** — 116 errors in 29 files (105 checked): 49 `no-untyped-def`, 28 `arg-type`, 11 `override`, 9 `union-attr`, … | [cmd 021] |
| Tests, CI-equivalent (no sandbox image) | `python -m pytest -q --tb=short -rs` | **FAIL** — 2 failed, 309 passed, 13 skipped (all 13: "Docker engine or image cerberus-sandbox:py3.11 not available"), 236 s | [cmd 023] |
| Tests, GitHub Actions @ 053e381 | run 38180652979, py3.11 and py3.12 | **FAIL** — identical: 2 failed, 309 passed, 13 skipped | [cmd 033–035] |
| Tests with Docker sandbox | same, after building the image (see note) | **FAIL** — 2 failed, 322 passed, **0 skipped**, 270 s | [cmd 037] |
| Docker integration tests alone | `pytest -v tests/test_docker_integration.py` | **PASS** — 13 passed | [cmd 044] |
| The 2 failing tests alone | `pytest -q tests/test_reproduction.py` | **PASS** — 14 passed (proves order dependence) | [cmd 030] |

Notes:

- **Sandbox image deviation.** `docker build sandbox/` fails here. Build containers have no DNS, and
  `deb.debian.org` is denied by this session's egress policy (HTTP 403) [cmd 024, 025]. The image used for the
  Docker runs was built from a scratch Dockerfile (in `outputs/`), based on `python:3.11` instead of `python:3.11-slim`
  plus `apt-get install git coreutils`, because the full image already ships git and coreutils. Everything else is identical:
  `pytest>=8,<9` and the same `git config --system` lines. The proxy CA was used for the pip step only and then deleted
  [cmd 027–029, 036]. Gate behaviour does not depend on the base-image difference; the run flags (§3) come from
  `harness/docker_sandbox.py`.
- Run [cmd 037] added `-p no:randomly`, a no-op here because pytest-randomly is not installed.
- **What the mypy errors are.** Besides missing annotations, there are real type holes:
  `repair/config.py:113` and `evaluation/smoke_runner.py:131,138,161` (`**dict[str, object]` into typed
  constructors), `repair/orchestration/graph.py:392,400-401` (`GateFeedback | None` dereferenced),
  `repair/tools/*.py` (11 `override`s narrow `Tool.run`'s argument type), `main.py:473` (`PatchSource` has no
  `transcripts`), and `harness/docker_sandbox.py:169-178` (env typing) [cmd 021]. None was turned into a failing test here.
- Ruff `B023` (7×, `agents/patch_agent.py:121-128`) is a **false positive**: `_record` is defined and called in
  the same loop iteration [cmd 022].
- **Cause of the two failures:** `repair/cli.py:213` (`tempfile.tempdir = root`, root = `<project>/artifacts/tmp`) is
  executed by `tests/test_repair_gate_integration.py:96` (`main.main(["agent", "demo", ...])`) and is never reset.
  Later `Sandbox()` roots (`harness/docker_sandbox.py:259`, `tempfile.mkdtemp`) then live under the project's
  `pytest.ini`, and JUnit classnames become `artifacts.tmp.cerberus_ws_….ws..cerberus.test_reproduce` [cmd 023]. In production this affects
  only host-unsafe runs launched from inside `autonomous-pr-fixer/`; Docker runs mount the workspace at `/workspace`.

---

## 2. Requirements matrix (Task 2)

Status: **E+M** = exists and measured (doc + number cited), **E+U** = exists, unmeasured (code only, or
tested but no metric), **E+T** = exists and verified by a test executed in this audit, **P** = partial,
**M** = missing. Paths are relative to `autonomous-pr-fixer/` unless they start with `docs/` or `deploy/`.

### Orchestration
| Requirement | Status | Evidence |
| --- | --- | --- |
| LangGraph typed state | E+U | `repair/orchestration/state.py` (`GraphState`, `GraphRepairState`); `docs/phase-3-langgraph.md`. No test in `tests/` imports `repair.orchestration` [cmd 052] |
| Checkpoints | E+U | `SqliteSaver` in `repair/orchestration/graph.py`; one smoke run with a fake model is described in `docs/phase-3-langgraph.md` ("Smoke-tested only … no test suite was added") |
| Resume | E+U | `agent resume RUN_ID` (`repair/cli.py`, `graph.py`) |
| Human approval | E+U | `human_review` `interrupt` (`graph.py`); GitHub `/cerberus approve` flow `github/issue_service.py:223-273`. No test covers either [cmd 052] |
| Budgets | E+M (tokens) / P (cost) | `repair/config.py:50-61` (attempts 3, tool calls 50, tokens 400k, 1800 s, $1.25/task, $15/evaluation); `TOKEN_LIMIT_EXCEEDED` at 409,273 tokens observed in `docs/how-to-run-live.md`. **The cost cap is silently off for models missing from `PRICES_PER_MTOK`** (`repair/agent.py:77`, `repair/llm/provider.py:16-18` lists only `claude-sonnet-5-5`) unless `LLM_INPUT/OUTPUT_PRICE_PER_MTOK` are set (`repair/config.py:97-98`). `evaluation/swebench_e2e.py cmd_run` has no evaluation-level cost cap |
| Cancellation | M | no cancel path (grep `cancel` → no hits [cmd 038]); only wall-clock timeouts (`max_run_seconds`, App `run_timeout_seconds`) |

### Agents
| Role | Status | Evidence |
| --- | --- | --- |
| Analyst | P | `analyze_issue` node (≤3 turns), same model (`docs/phase-3-langgraph.md`) |
| Architect / Planner | M | — |
| Developer(s) | P (one) | one tool-calling agent, `repair/agent.py`; `generate_patch` node. No parallel developers |
| QA | P (not an agent) | the deterministic gate RED→BASELINE→GREEN→REGRESSION→SCOPE→ADMISSION (`main.py`, `harness/`); measured: v1 benchmark `benchmark/reports/v1-docker.md`, external `evaluation/external/report.md` (11/11 expected verdicts) |
| Debugger | P | `diagnose_failure` / `diagnose_regression` nodes (`graph.py`) |
| Security | M | no static/security stage in the gate (`docs/cerberus-current-architecture.md` §1, still true) |
| Reviewer | P (human) | `human_review` interrupt; `/cerberus approve|reject` |
| Release | M | output is a draft PR only; "Cerberus never merges" (`docs/security.md`) |

### Execution sandbox (`harness/docker_sandbox.py`)
| Requirement | Status | Evidence |
| --- | --- | --- |
| Non-root | **M** | no `--user` in `container_args` (`docker_sandbox.py:413-435`); image has no `USER`; probe prints uid `0` [cmd 047] |
| CPU / memory / PIDs limits | E+T | `--cpus 2 --memory 2g --memory-swap 2g --pids-limit 256` (`:420-423`); `test_memory_and_pid_limits_are_applied`, `test_pid_limit_stops_process_explosion` PASS [cmd 044] |
| Network off | E+T | repair container `--network none` (`:458`); `test_repair_container_has_no_network` PASS [cmd 044]. Setup container is `bridge` by design (`:364`) |
| Read-only root FS | **M** | no `--read-only`; probe `touch /usr/local/...` succeeds [cmd 047] |
| Mounts | E+T / P | one rw bind mount of the workspace (`:431`) + 512 MB tmpfs `/tmp` (`:426`); `test_container_sees_the_workspace_and_not_the_host` PASS. **No size bound on the bind mount**: 1 GiB write landed on the host disk; `/tmp` stopped at 512 MiB [cmd 047] |
| Timeouts | E+T | in-container `timeout -s KILL` (`:79`); `test_timeout_kills_the_process_inside_the_container` PASS [cmd 044] |
| Cleanup | E+T | `--rm`, label, PID-1 reaper with max lifetime, `kill -9 -1` after each command; `test_background_processes_do_not_outlive_their_command`, `test_orphaned_container_stops_and_removes_itself` PASS [cmd 044] |
| Output bounds | **P** | `_bound_output` truncates to 500,000 chars **after** the whole output is in host memory (`:385-392`, `:472-482`); 1000 MB stdout → host peak RSS 14 → 2877 MB [cmd 047] |
| Audit log | P | per-run `run.json` (schema in `harness/run_artifact.py`), JSON event log (`harness/logger.py`), App run rows "the audit trail" (`github/run_store.py:6`). No per-command exec audit record |

### Git isolation
| Requirement | Status | Evidence |
| --- | --- | --- |
| Worktree isolation | P (clone, not worktree) | per-run `git clone --no-checkout --no-hardlinks -c core.autocrlf=false` into a 0700 temp root (`docker_sandbox.py:259, 302-306`); host never runs git in the workspace after repository code runs (`CERBERUS_PROGRESS.md` "No host git after untrusted code runs"). grep `worktree`: no hits [cmd 038] |

### Repository intelligence
| Requirement | Status | Evidence |
| --- | --- | --- |
| Tree-sitter | E+M | `repair/retrieval/chunking.py`; part of the measured pipeline below |
| BM25 | E+M | `repair/retrieval/bm25.py`; Recall@10 0.776 (best chunk) / 0.864 (sum-of-top-3) on 120 SWE-bench Verified instances vs 0.487 Phase 1 localizer, +0.289 [+0.175, +0.404], McNemar p = 7.7e-06 (`evaluation/phase2_report.md`, `docs/final-notes.md`) |
| Embeddings | E+M | `repair/retrieval/embeddings.py`, `vector.py` (fastembed + Qdrant); vector bge-small R@10 0.912, hybrid 0.963 on the 40-subset; hybrid vs BM25-sum3 R@1 +0.150, p = 0.016 uncorrected (same sources). Cold hybrid index of one Django commit: 51 min on the laptop |
| Dependency graph | M | no import/call graph (grep [cmd 038]); only a test→source map (`retrieval/indexer.py:54-60`, `retrieval/ast_index.py`) |
| Incremental index | E+U | chunk cache keyed by commit SHA, re-index of changed files after edits (`repair/retrieval/service.py:3-4, 67-85`); no measurement of the incremental path |
| Retrieval in the agent | E+U | `retrieve_code` tool, off by default; end-to-end effect "only 1 of 18 planned runs complete" (`docs/final-notes.md`) |

### Persistent memory
| Requirement | Status | Evidence |
| --- | --- | --- |
| Cross-run agent memory | M | no memory store (grep [cmd 038]). SQLite run store and LangGraph checkpoints are run state, not memory |

### GitHub
| Requirement | Status | Evidence |
| --- | --- | --- |
| Issue ingestion | E+T (this audit's probe only) / E+U (live) | `cerberus-fix` label or `/cerberus fix` (`github/app_service.py:204-243`, `github/issue_service.py`). `docs/phase-4-github.md`: "tests for this flow (skipped on request)"; no test in `tests/` references `issue_service`, `run_fix`, `cerberus-fix`, `/cerberus fix` or `/cerberus approve` [cmd 052]. The probe [cmd 045] is the only executed test of `run_fix` |
| PR verification (Check Run) | E+M | live on `MuthuVarshith/VoteVault-`: 5 PRs, 5 verdicts as predicted; `MuthuVarshith/test-repository` 2 PRs (`CERBERUS_PROGRESS.md` test log 2026-09-18) |
| Branches / commits / PRs | E+U | `github/pr_publisher.py` (host clone at base SHA, token via `GIT_CONFIG_*`, draft only, refuses `.github/workflows/` at `:295`). Live publishing "covered only by mocked tests" (`CERBERUS_PROGRESS.md`) |
| Checks | E+M | Check Runs (`github/client.py`, `github/check_report.py`); see live runs above |
| CI monitoring | M | no `check_suite` / `workflow_run` / status handling (grep [cmd 038]) |
| Least privilege | E+U | documented permission set without Workflows (`docs/phase-4-github.md` Setup; `github/app_auth.py`). Not checked against a live installation here: BLOCKED (no App credentials in this environment) |

### Observability
| Requirement | Status | Evidence |
| --- | --- | --- |
| Traces | E+U | Langfuse (`repair/observability/langfuse.py`), node spans (`Tracer.node`); no committed trace or measurement |
| Tokens | E+M | `RepairState.input_tokens/output_tokens/total_tokens` (`repair/state.py:119-121`); per-task totals in `docs/phase1-results.md` and `docs/how-to-run-live.md` (split not reported) |
| Cost | E+U | `estimated_cost` (`repair/state.py:122`); all measured runs were free tier, cost $0 (`docs/phase1-results.md`) |
| Latency | E+M | wall time per task in `docs/phase1-results.md` (3–50 min, free-tier pacing); gate-only times in committed results (§5) |
| OpenTelemetry | M (first-class) | no OTel exporter in project code (grep [cmd 038]); OTel packages are only transitive deps of `langfuse` (`requirements.lock`) |

### Evaluation
| Requirement | Status | Evidence |
| --- | --- | --- |
| v1 benchmark | E+M | 24 instances, SHA-256 manifest (`benchmark/MANIFEST.json`); `benchmark/reports/v1-docker.md`: per-instance decisions identical to the host record; median 10.0 s / p90 13.0 s; committed results re-parsed: median 10.035 s over 24 [cmd 050] |
| cerberus-localization-v1 | E+M | 120 instances + 40-subset, `evaluation/localization/MANIFEST*.json`, `evaluation/phase2_report.md` (numbers above) |
| SWE-bench Verified 25-subset | P (E+M for 5 gold validations; resolved rate M) | `evaluation/swebench_e2e/subset-v1.jsonl`, sha256 `99878bad…a434` matches the manifest [cmd 040]; 7 xarray, 7 sphinx, 5 pytest, 4 pylint, 1 requests, 1 flask [cmd 040]. Gold validation 4/5 ADMITTED (Wilson 95 % [0.376, 0.964]) [cmd 050, 051]. **No agent run and no official scoring yet** (`docs/how-to-run-swebench.md`) |
| Real-model repair rate | E+M (tiny n) | 10/10 valid tasks admitted and hidden-pass (Wilson [0.722, 1.000]); 0/11 false admissions (Wilson upper 0.259 — *not* zero probability) (`docs/phase1-results.md`, [cmd 051]) |

### API, auth, data, UI
| Requirement | Status | Evidence |
| --- | --- | --- |
| HTTP API | P | only `GET /health`, `POST /webhook` (`github/webhook_handler.py:88-123`); REST `/runs` "Not implemented" (`docs/phase-4-github.md`) |
| Auth | E+U | HMAC-SHA256 webhook verification, fail-closed (`webhook_handler.py:41-61`); App JWT RS256 (`github/app_auth.py`) — covered by `tests/test_github_app.py` (passed in [cmd 023/037]) |
| RBAC | P | delegated to GitHub repo permission (write/maintain/admin) + `author_association` (`app_service.py:260-263, 295-298`); no own roles |
| Rate limiting | P | per-repo hourly cap, per-user cooldown (`app_service.py:275-283`); **bypassed by `synchronize`** (§3 F-GH-2) |
| Database / migrations | P | SQLite (`github/run_store.py`), schema evolution by ad-hoc `ALTER TABLE … ADD COLUMN` (`:118`); no migration versioning; no Postgres |
| Frontend | M | static page `site/index.html` only; the old dashboard was removed (`CERBERUS_PROGRESS.md` Phase 0) |

### Documentation drift found while building the matrix
- `docs/security.md` still says the label gap includes "PRs from forks" and marks the fork exclusion and the approval flow
  "(in progress, agent D)". The code now ignores fork `synchronize` (`app_service.py:217-220`), and the issue flow is merged.
- `CERBERUS_PROGRESS.md` header says branch `cerberus/verification-gate`, "nothing pushed".
- `docs/how-to-run-swebench.md` requires `swebench==4.1.0` ("5.x … rejects `--namespace`"), but `pyproject.toml:30` declares `swebench>=4.0`.
- `docs/phase-4-github.md` says issue text goes "through a spec file, not argv". That is true for issue repairs, but PR verification still passes
  title and body as argv (`app_service.py:455-456`).

---

## 3. Security review (Task 3)

Against `docs/security.md`. **Verified-by-test** means an executed command in this audit reproduced the
behaviour; **read** means it was established by reading code only.

| ID | Severity | Location | Finding and concrete exploit scenario | Verified |
| --- | --- | --- | --- | --- |
| F-GH-1 (known gap) | Medium | `github/app_service.py:216-222` | A `synchronize`/`reopened` event on a same-repo PR that carries the `cerberus` label sets `needs_permission = False`; the pusher is never checked. Scenario: a maintainer labels PR #N once. Later anyone who can push to that branch triggers runs and gets a fresh Check Run on the new head, possibly after their write access was downgraded (e.g. a branch left writable by a deploy key or ruleset bypass, or a user moved to triage), with no fresh check. Forks are correctly excluded (`:217-220`) | **test** — `test_probe_synchronize_on_labeled_pr_skips_permission_check`: a user with permission `none` is queued, zero permission lookups [cmd 045] |
| F-GH-2 | Medium | `github/app_service.py:268` | `_rate_limit` is applied only when `needs_permission` is true, so label-driven `synchronize` runs skip both the per-repo hourly cap and the per-user cooldown. Scenario: 50 quick pushes to a labelled PR queue 50 runs of up to 3600 s each. They serialize per repo and starve every other run in that repo; each also holds a FastAPI threadpool worker (`webhook_handler.py:121`) | **test** — `test_probe_synchronize_bypasses_rate_limits`: cap 1/h, cooldown 10,000 s, 5/5 queued [cmd 045] |
| F-GH-3 | Medium | `github/app_service.py:348-349` | `verify_pr` re-reads the PR at execution time and verifies `pr["head"]["sha"]`, not the head that was labelled or commented on (`Job.head_sha` from the event is overwritten). Scenario: a maintainer reviews a fork PR at commit A and comments `/cerberus verify`. While the job waits behind the per-repo lock, the fork author pushes B. Cerberus then runs B's test code and posts a Check Run on B. That is untrusted code nobody approved, and the result can satisfy a required check | **test** — `test_probe_verify_runs_head_at_execution_time_not_at_approval`: check run and `--head` are B [cmd 045] |
| F-GH-4 | Medium | `app_service.py:301` vs `github/issue_service.py:142-146` | `/cerberus fix` is authorised against the issue body in the webhook payload, but `run_fix` fetches the body again and uses that test and text. An issue author needs no write access to edit their own issue. Scenario: an outsider files an issue with a harmless reproduction test; a maintainer comments `/cerberus fix`; the outsider edits the body to a different test and prompt-injection text. That runs in the sandbox, steers the model, and spends the repo's quota. Admission still needs the gate, and a PR still needs `/cerberus approve` | **test** — `test_probe_issue_fix_uses_issue_body_at_execution_time`: the spec holds the swapped test [cmd 045] |
| F-SB-1 | Medium | `harness/docker_sandbox.py:385-392, 472-482` | `docker exec` output is captured whole (`capture_output=True`) and only then truncated to 500,000 chars. Scenario: a test that prints for the 60 s default command timeout makes the host Cerberus process allocate GBs. On the default `t3.medium` (4 GiB, `deploy/aws/terraform/variables.tf:7-11`) the App host hits OOM | **test** — 1000 MB stdout → host peak RSS 14 → 2877 MB, kept 500,065 chars [cmd 047] |
| F-SB-2 | Medium | `docker_sandbox.py:431` | The workspace bind mount is unbounded (only `/tmp` has a 512 MB tmpfs). Scenario: a test writes until the host disk is full (40 GB default root volume, `variables.tf:13-17`), breaking Docker, SQLite and every other run | **test** — 1 GiB written to `/workspace` landed on the host; the same write to `/tmp` stopped at 512 MiB [cmd 047] |
| F-SB-3 | Low (defence in depth) | `docker_sandbox.py:413-435`, `autonomous-pr-fixer/sandbox/Dockerfile` | The container runs as uid 0 with a writable root FS; mitigated by `--cap-drop ALL`, `no-new-privileges` and the default seccomp profile (all verified). Scenario: a kernel/runc escape needs fewer steps from root; repository code can also rewrite the image's own tooling (`/usr/local/bin/pytest`) for the rest of that run | **test** — uid 0, `touch /usr/local/...` succeeds [cmd 047]; caps/NoNewPrivs [cmd 044]; seccomp `builtin` [cmd 046] |
| F-SB-4 | Low | `docker_sandbox.py:364` | The setup container runs with `--network bridge` and executes the repository's setup (from the base commit) and package installs. Exfiltration of secrets is blocked: no host env enters (`test_host_environment_does_not_cross_into_container` PASS), and IMDS is unreachable on the AWS deployment (`deploy/aws/terraform/main.tf:137-140`, IMDSv2 + hop limit 1). Remaining risk: a malicious dependency can reach the VPC and the host bridge IP | read (+ test for env [cmd 044]) |
| F-DEP-1 | High (deployment) | `deploy/aws/terraform/user_data.sh.tftpl:19` | The `cerberus` service user is in the `docker` group, which is root-equivalent on the host. The App parses untrusted webhooks, runs host git on fetched repos, and (if configured) runs an external agent on the host (`main.py --agent`, "runs on the host, outside the sandbox"). Any code execution in that process becomes host root and reads `/etc/cerberus/github-app.pem` and model keys. Fix direction: a separate least-privilege launcher, rootless Docker, or a socket proxy | read |
| F-DEP-2 | Medium (supply chain) | `user_data.sh.tftpl:24, 28`; `deploy/aws/scripts/update.sh:9, 16-18`; `variables.tf:25-28` | Deploys `git_ref = "upgrade/final"` (mutable branch) and installs `requirements.txt` (`>=` ranges), not `requirements.lock`. Scenario: a later push to the branch or a malicious new upstream release reaches production at the next boot or update | read |
| F-DEP-3 | Medium (ops) | `.github/workflows/deploy-aws.yml:56-59`, `deploy/aws/terraform/versions.tf` | The manual `apply` job uses local Terraform state on an ephemeral runner (no backend is configured), so state is lost after each run. A second `apply` creates duplicates and `destroy` from CI is impossible. Applies are gated only by an `aws` environment whose reviewers "should" be added (comment at `:42`) | read |
| F-SEC-1 | Low | `deploy/aws/scripts/put-secrets.sh:14` | Secrets are passed to `aws ssm put-parameter --value "$2"` as argv, visible in the operator machine's process list while it runs (the prompts themselves use `read -s`) | read |
| F-SEC-2 | Low | `app_service.py:467-469`, `issue_service.py:35-37` | Model API keys are forwarded to the PR-verification CLI subprocess, which needs no model; they stay host-side (never in the sandbox, verified by `test_host_environment_does_not_cross_into_container`). Least privilege only | read |
| F-GH-5 | Low | `app_service.py:455-456` | PR/issue title and body go to `main.py` as separate argv tokens. They **cannot inject options**, but a body that is a single flag-like token (`--demo`, `--agent-command=…`) makes argparse exit 2, so the run ends ERROR (nuisance DoS by the PR or issue author) | **test** [cmd 048] |
| F-GH-6 | Low | `github/webhook_handler.py:103-119` | No request-size limit, and routing does blocking GitHub API calls inside the async handler. Port 8000 is restricted to GitHub hook CIDRs, but in HTTPS mode Caddy exposes 80/443 to `0.0.0.0/0` (`main.tf:53-62`). HMAC rejects forgeries, but only after the whole body is read | read |
| F-COST-1 | Low (budget safety) | `repair/agent.py:77`, `repair/llm/provider.py:16-18` | The per-task cost cap is silently disabled for every model except `claude-sonnet-5-5` unless `LLM_INPUT/OUTPUT_PRICE_PER_MTOK` are set; the SWE-bench runner has no total cap. Scenario: a paid run on `claude-opus-5-5` is bounded only by tokens (≤ $8.00/task at 400k tokens, all output) | read; projection [cmd 050] |

Controls that held when checked (**PASS**): HMAC verification fails closed (`webhook_handler.py:48-61`, covered by
`tests/test_github_app.py` in [cmd 023]); fork `synchronize` ignored (`:217-220`); `/cerberus approve` binds the run to
the same repo and issue (`issue_service.py:121`) and refuses non-ADMITTED runs (`:235-241`); publisher refuses
`.github/workflows/` (`pr_publisher.py:295`, and the App has no Workflows permission); token never in argv/URL
(`pr_publisher.py:84-89`); sandbox network-off, caps, limits, cleanup and symlink safety (13/13 [cmd 044]);
EC2 IMDSv2 + hop limit 1 (`main.tf:137-140`); agent tools refuse traversal, credential-like names and test-file
writes (`repair/tools/base.py:41-86`; tests passed in [cmd 023]).

---

## 4. Power analysis (Task 4)

Script: [`power_analysis.py`](power_analysis.py) (numpy only, deterministic seeds). Output: `outputs/042.txt` [cmd 042].
Sanity checks [cmd 043]: the closed form P(Bin(25, 0.30) ≥ 6) = 0.807 matches the script's no-loss figure, and type-I error
at zero gain is 0.015–0.032 for the k = 3 test (≤ α, conservative) and 0.019 for exact McNemar.

**Pre-registered design assumed.** Paired, same instances in both arms; ACR on the eligible set (gold patch
ADMITTED by the gate); α = 0.05 two-sided; 80 % power.
k = 1: exact McNemar. k = 3: per-instance success rate in {0, ⅓, ⅔, 1}, and a two-sided sign-flip permutation test
on the mean per-instance difference (the instance, not the run, is the unit).
**Outcome model (assumption).** `logit P = μ + u_i (+β in arm B)`, `u_i ~ N(0, σ²)`. σ sets how much instances
differ, and with it the discordance: σ = 0 means independent arms (most discordance); σ = 3 means most instances
are always or never solved. "No-loss" is the McNemar best case (p10 = 0).

Smallest detectable absolute ACR gain:

| n eligible | baseline ACR | k = 1 McNemar, no-loss bound | k = 1, σ = 0 | k = 1, σ = 1.5 | k = 1, σ = 3 | k = 3, σ = 0 | k = 3, σ = 1.5 | k = 3, σ = 3 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 25 | 0.2 | +0.30 | +0.43 | +0.38 | +0.33 | +0.24 | +0.21 | +0.18 |
| 25 | 0.4 | +0.30 | +0.43 | +0.38 | +0.33 | +0.26 | +0.22 | +0.19 |
| 20 | 0.2 | +0.37 | +0.49 | +0.43 | +0.39 | +0.28 | +0.24 | +0.21 |
| 20 | 0.4 | +0.37 | +0.47 | +0.43 | +0.39 | +0.29 | +0.25 | +0.22 |

k = 3 figures are Monte Carlo (1000 simulations × 999 flips; power SE ≈ 0.013), so treat them as ±0.01–0.02.

Reading it:
- At k = 1, McNemar needs at least 6 discordant pairs all in one direction (2·0.5⁶ = 0.031). With 25 instances that requires a gain of
  **≥ 0.30 even if the treatment never breaks a solved instance**.
- k = 3 buys roughly 0.1–0.2 of detectable effect for 3× the runs.
- n = 20 is the realistic case if gold validation keeps refusing about 1 in 5 (4/5 so far, [cmd 050]).
- Discordance implied at the k = 1 threshold (n = 25): 9–14.5 expected discordant pairs [cmd 042]. The first real
  paired run should report p10/p01 so this σ can be checked rather than assumed.
- Practical consequence: this subset can confirm a **large** effect (≈ +0.2 with k = 3). It cannot rank retrieval
  variants whose differences are a few points. Either pre-register only large-effect questions or enlarge the eligible set
  (the selection rule found 29 eligible; extending `RECIPES` adds more).

---

## 5. Measured cost and time per task (Task 5)

**Committed per-run files: none.** `git ls-files` matches no `results/`, `artifacts/`, `run.json` or task-results
path; the only `results/` directories are localization benchmark outputs (`evaluation/localization/results/`, no
model calls) [cmd 008]. Everything below is parsed from committed gate-only result files and doc tables by
[`cost_time_estimate.py`](cost_time_estimate.py) [cmd 050]. **BLOCKED:** requests per task and the input/output
token split. `agent_run.json` records both (`repair/state.py:107, 119-121`), but those files live in the git-ignored
`results/` on the development machine.

Measured:

| Quantity | Value | Source |
| --- | --- | --- |
| Gate only, v1 benchmark (Docker), per instance | n = 24, median 10.035 s, max 13.9 s | `benchmark/reports/v1-docker-results.json` [cmd 050] |
| Gate only, external repos (Docker), per variant | n = 11, median 32.1 s, max 43.7 s | `evaluation/external/results.json` [cmd 050] |
| Gate only, SWE-bench gold validation | 60.5 / 230.3 / 584.7 / 429.0 / 60.8 s (median 230.3) | `evaluation/swebench_e2e/validated-instances.jsonl` [cmd 050] |
| Agent runs, Phase 1 (free tier) | 11 runs: tool calls median 13 (6–18), tokens median 49,419 (12,857–264,958), wall median 17 min (3–50) | `docs/phase1-results.md` table [cmd 050] |
| Agent runs, live s4 (laguna free, T = 0) | sqlparse 22 tool calls / 409,273 tokens (token limit); boltons 15 / 134,592 ADMITTED; more-itertools 4 / 11,757 (quota 429) | `docs/how-to-run-live.md` [cmd 050] |
| Model requests per task | **not measured on this branch**; docs state 15–40 | `docs/how-to-run-live.md` |
| Cost of all measured runs | $0 (free tiers) | `docs/phase1-results.md` |

Free-tier wall time is dominated by pacing (15 s between requests, retries) (`docs/phase1-results.md`), so
those minutes say nothing about a paid key.

**Projection for one baseline arm on the 25-instance subset** [cmd 050]. Inputs: 50 requests/day and 15–40
requests/task (`docs/how-to-run-live.md`); budget defaults (`repair/config.py:50-55`). Prices are from the Anthropic pricing page
`https://platform.claude.com/docs/en/about-claude/pricing`, fetched 2026-12-14 [cmd 039]:
`claude-sonnet-5-5` $2 in / $10 out per MTok (also in `repair/llm/provider.py:17`); `claude-haiku-5-5`
$0.10/$0.50 up to 100k-token prompts, $0.50/$2.50 above; `claude-opus-5-5` $4/$20. The repo code
does not use prompt caching (no `cache_control` in `repair/llm/anthropic.py`), so cache prices are not applied.

| | k = 1 (25 tasks) | k = 3 (75 tasks) |
| --- | --- | --- |
| Free tier, 15 req/task | 375 requests → 7.5 days (9 days if a task must fit one day's quota) | 1,125 → 22.5 days (25) |
| Free tier, 40 req/task | 1,000 → 20 days (25) | 3,000 → 60 days (75) |
| Paid `claude-sonnet-5-5`, ceiling | ≤ $31.25 ($1.25/task cap, + ≤ 1 call overshoot) | ≤ $93.75 |
| Paid `claude-sonnet-5-5` at measured token totals (other models' tokenizers; split unknown) | $3.24–$16.20 at 64,784 tok/task; $6.73–$33.65 at 134,592 | $9.72–$48.59; $20.19–$100.94 |
| Paid `claude-haiku-5-5`, ceiling (no cost cap applies) | ≤ $25.00 | ≤ $75.00 |
| Paid `claude-opus-5-5`, ceiling (no cost cap applies) | ≤ $200.00 | ≤ $600.00 |
| Gate time alone (no model) | 0.4 h (1 submission, fastest) … 12.2 h (3 submissions, slowest) | 1.3 … 36.5 h |
| Model latency on a paid key | **UNKNOWN** (never measured) | **UNKNOWN** |

A paired baseline-vs-treatment study doubles every row. Two practical constraints:

- `evaluation/swebench_e2e.py cmd_run` refuses an existing experiment ID and has no skip/resume, so a run halted
  by a daily quota has to be continued manually with `--only` under new IDs.
- A 20–75-day free-tier schedule does not fit an ephemeral cloud session. A paid key finishes one k = 1 arm in hours.

---

## 6. Smallest milestone to a first real SWE-bench Verified resolved number (Task 6)

**Can this cloud environment do it? Not as configured — BLOCKED, with three specific causes:**

| Need | Here | Evidence |
| --- | --- | --- |
| Linux (`resource` module) | PASS | [cmd 041] |
| Docker engine | PASS after starting `dockerd` by hand | [cmd 012, 013] |
| x86_64 for prebuilt `swebench/sweb.eval.x86_64.*` images | PASS | [cmd 041] |
| Gate sandbox image | PASS with the base-image deviation of §1 (`deb.debian.org` denied) | [cmd 025, 029] |
| Dataset (`verified.parquet` from Hugging Face) | **BLOCKED** — `huggingface.co` denied (HTTP 403) by this session's network policy | [cmd 041] |
| Free disk ≥ `MIN_FREE_GB = 120` (`swebench_e2e.py:41`) before pulls | **FAIL** — 57 GB free | [cmd 041] |
| Docker Hub pulls | INCONCLUSIVE — reachable, but one anonymous pull got `429 Too Many Requests` | [cmd 026, 027] |
| Repository mirrors (`github.com`) | PASS (github.com reachable) | [cmd 001] |

The network block can be fixed in the environment settings (Network access → add `huggingface.co` under Allowed
domains; https://code.claude.com/docs/en/cloud-environments#network-access). Docker Hub needs authenticated pulls or
patience. Disk is a fixed per-session allowance, so a Linux host or VM with ≥ 150 GB is the safer place for scoring.

**Milestone M1: "one resolved number, k = 1, one arm", smallest path.**
1. **Fix CI first** (one line: reset `tempfile.tempdir`, or have the test pass `CERBERUS_TMPDIR`) so that every later
   change is judged on a green baseline.
2. **Validate all 25 gold patches** through the gate: `python evaluation/swebench_e2e.py validate` (no model; 20 remain;
   about 1–3.3 h at the measured 60–585 s each). This fixes the eligible set *E* (expect about 20).
3. **Official-harness sanity check:** run `--fake gold` on *E* and `score` it with `swebench==4.1.0` on Linux. Every gold
   instance must come back `resolved`; any that doesn't is an environment mismatch to exclude *before* agent runs.
4. **Pre-register** (commit a file): model, temperature/seed, budgets (raise `MAX_EVALUATION_COST`, and set
   `LLM_*_PRICE_PER_MTOK` if the model is not `claude-sonnet-5-5`), `--retrieval none`, `orchestrator=loop`, metrics
   ACR / FAR with Wilson CIs, and the analysis in §4.
5. **One agent arm, k = 1, on *E*** with a paid key (≤ $31.25 at the Sonnet 5.5 cap), then `score`.
   Report resolved, admitted, ACR = admitted ∧ resolved / |E|, FAR = admitted ∧ ¬resolved / admitted, with Wilson 95 % CIs.
   Commit `results.jsonl`, `summary.json` and the per-task `agent_run.json` so requests, input/output tokens and latency
   are measured for the first time.

On the free tier, M1 step 5 is 7.5–25 days of daily batches (§5) and is not suitable for an ephemeral session.
Treatment arms and k = 3 come after M1, and only for effects that §4 says this subset can detect.

---

## 7. What was not done, and why

- No existing file was modified. No PR was opened, nothing was merged, and no branch other than `cerberus-x/phase0-audit` was touched.
- No model was called (no key; the decision on model access is the user's).
- Live GitHub App permissions, Langfuse traces and the SWE-bench official harness: **BLOCKED** (no credentials or
  dataset access here; see §6).
- The sandbox image was built from a documented deviation (§1), not the repository's Dockerfile.
