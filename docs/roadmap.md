# Roadmap status

What the roadmap asks for, where it is in the code, and what has not been shown yet. "Built" means the code and
its tests exist. It does not mean a measured improvement: numbers appear only where a run produced them.

| Priority | Item | Status | Where |
| --- | --- | --- | --- |
| 1 | Native tool calling; the model picks its own tools | built | `repair/agent.py`, `repair/tools/` |
| 1 | Inspect files and test failures | built | `read_file`, `search_code`, `read_test`, `run_test` |
| 2 | Execution tracing | built | `agent_run.json`, `agent.log`, Langfuse (optional) |
| 2 | Success rate, cost per fix, attempts | built | `agent evaluate` (experiments), `agent stats` (everyday runs) |
| 3 | AST index and code search | built | `retrieval/ast_index.py`, `find_symbol`, `find_references` |
| 3 | Keyword + semantic retrieval | built, opt-in | `RETRIEVAL=bm25` or `hybrid-bge-small`; [report](../autonomous-pr-fixer/evaluation/phase2_report.md) |
| 3 | Dependencies | built | `find_dependencies` |
| 3 | Earlier repairs | built, opt-in | `REPAIR_HISTORY=1`, tool `repair_history` |
| 4 | Stateful graph, checkpoints, retries, conditional routing | built, opt-in | `--orchestrator langgraph`; [notes](phase-3-langgraph.md) |
| 4 | Approval before risky changes | built, opt-in | `--review-risky`; the GitHub App always asks, whatever the risk |
| 4 | Continuous verification in GitHub Actions | built | `.github/workflows/ci.yml`, including the sandbox tests against real Docker |
| 4 | Monitoring | built | `GET /ready`, `GET /metrics`; [setup](integrations.md#monitoring) |
| 5 | Slack, Jira, MCP | built, off until configured | [integrations](integrations.md) |
| 6 | AI SRE incident commander | built: alerts, triage, issues, repair of Python crashes and of problems a maintainer describes, drafts of that description, reports | `POST /alerts`, `agent incidents`; [guide](incident-commander.md) |
| 7 | Multi-repository operations | built: each repository alone, and together where the manifest says `uses` | `agent multi`; [notes](incidents-and-multi-repo.md) |

## Languages

What depends on the language is in one place per language, `autonomous-pr-fixer/harness/languages/`.

| Language | Status |
| --- | --- |
| Python | supported; the 24 benchmark decisions did not change with the move into a language pack |
| JavaScript, TypeScript | the gate and the repair agent's tools are built ([what was measured](javascript.md#measured)); how often a free model fixes such bugs is not measured |
| HTML, CSS, Angular | the gate is built and checked on small projects, with tests in a real browser ([limits](javascript.md#limits)); real fixes are not measured |
| Java, C# | the gate and the repair agent's tools are built; measured on few real fixes ([Java](java.md#measured), [C#](csharp.md#measured)); how often a free model fixes such bugs is not measured |
| SQL | not started. It needs a real database in the sandbox and a comparison of query results |
| How a page looks | a Playwright test can check sizes, colours and visibility; comparing pictures is not started |

## Waiting for a measurement

| Addition | Why it is not there | What would justify it |
| --- | --- | --- |
| Qdrant as a server | Qdrant already runs in-process for the hybrid retriever, on one repository at a time | index or query time that dominates a run, or several workers sharing one index |
| PostgreSQL | One process writes a small SQLite file | more than one App instance |
| Redis / a queue | Runs wait in the same process | `cerberus_queue_wait_seconds_max_24h` staying above what users accept while the host has spare capacity |
| LangSmith | Langfuse covers the same need | nothing at present |

## Not measured yet

Whether `find_dependencies`, `repair_history`, hybrid retrieval or the graph raise the repair success rate. `bm25` and the
graph were each run on the 12 tasks against the defaults ([comparison](evaluation-local-model.md)): all three fixed 12 of 12,
the model never called the retrieval tool, and the graph needed more model calls on 10 tasks. Both stay off. The defaults leave
nothing to improve on those tasks, so a benefit can only show on harder ones. `find_dependencies` is always offered, so
experiments from before it was added used a different tool set and are not a like-for-like baseline.

Whether the fix rate changes with any of this. Locating edits by content did what it was added for: 4 of 17 edits were
refused instead of 38 of 50, over the same 12 tasks ([second run](evaluation-local-model.md)). The fix rate went from 11 to
12 of 12, which is too small a difference to count.

## Next, from the 18 real bugs

In this order ([report](evaluation-local-model.md#real-bugs-18-fixes-made-upstream-in-2026)). 1 to 3 are built and
[checked on the trial's patches](evaluation-local-model.md#after-the-trial-the-gate-on-the-same-patches); the rest is not.

1. **Do not admit unrelated changes.** Built for whole files. An unrelated edit inside a file the fix needs is still admitted.
2. **Allow the right files.** Built: the default scope is the package of the localized file.
3. **Leave the agent's own scratch files out of a patch.** Built.
4. **Use fewer tokens per call, or allow more.** 11 of 13 misses stopped at 400,000. Rerun those 11 to see if it helps.
5. **Set up more projects automatically.** PEP 735 `[dependency-groups]` are ignored.
6. **Two false refusals.** Test names that contain the current time, and files written by the install step.

## Next, once there is evidence

- **Repairing incidents without asking anyone.** Without a crash, a model can draft what the code should do, and a
  maintainer has to confirm it. Leaving the person out needs an outcome that can be checked, as RED/GREEN/REGRESSION does
  for crashes.
- **Testing patches together for compiled or namespace packages.** The joint check copies Python source, so these are
  reported as `COULD_NOT_RUN`.
