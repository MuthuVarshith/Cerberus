# Evaluation with a local open model

**Latest: [12 of 12 tasks fixed in the second run](#second-run-all-12-tasks-with-the-new-edit-handling)**, after 11 of 12 in
the first. The sections up to there describe the first run.

The 12 tasks of [Phase 1](phase1-results.md), run again with `gpt-oss-20b` on one 4-core cloud machine without a GPU.
No key, no paid model, $0. Numbers come from
[`results/roadmap-gptoss20b-run1/`](../autonomous-pr-fixer/results/roadmap-gptoss20b-run1/report.md), Cerberus `e7c9165`.

## Result

- **11 of 12 tasks were fixed**, each with the first patch submitted to the gate (95% interval for the fix rate:
  62% to 99.8%).
- **All 11 admitted patches pass the hidden tests.** No false admission was observed in 11 measured, which is not a rate
  of zero: the 95% interval reaches 28%.
- **`ext-boltons-backoff` was not fixed.** It reached the 400,000-token limit with all 11 of its edits refused, so the gate
  never saw a patch.

| Task | Result | Time | Tokens | Edits refused |
| --- | --- | --- | --- | --- |
| textkit: truncate shortens text that fits | admitted | 5 min | 18,605 | 0 of 1 |
| textkit: slugify ignores separator | admitted | 7 min | 26,385 | 0 of 1 |
| textkit: camel_to_snake merges acronyms | admitted | 23 min | 46,463 | 3 of 4 |
| intervals: merge shrinks intervals | admitted | 55 min | 347,920 | 17 of 18 |
| intervals: merge out of order | admitted | 3 min | 13,877 | 0 of 1 |
| intervals: contains excludes end point | admitted | 4 min | 23,052 | 0 of 1 |
| money: split loses cents | admitted | 7 min | 27,896 | 0 of 1 |
| money: thousands separators | admitted | 5 min | 37,789 | 0 of 1 |
| money: banker's rounding | admitted | 5 min | 32,907 | 0 of 2 |
| ext sqlparse-332 | admitted | 32 min | 150,157 | 0 of 1 |
| ext boltons: backoff with factor 1.0 | **token limit** | 64 min | 407,236 | 11 of 11 |
| ext more-itertools: `last()` | admitted | 33 min | 166,355 | 7 of 8 |

The last column counts `edit_file` and `apply_patch` calls in each run's `agent_run.json`, which is not in git.

## Against Phase 1

| | Phase 1 | This run |
| --- | --- | --- |
| Models | `gemini-3.8-flash`, `poolside/laguna-s-2.1:free` | `gpt-oss-20b`, local |
| Tasks with a valid result | 10 of 12 | 12 of 12 |
| Fixed, of those | 10 of 10 | 11 of 12 |
| Hidden tests on admitted patches | 10 of 10 pass | 11 of 11 pass |
| sqlparse-332 and more-itertools | no valid result | both fixed |
| boltons | fixed | not fixed |

**This does not show that one setup is better.** The model, the tool set, the machine and the time limit (90 minutes here,
30 in Phase 1) all differ, there is one run per task, and 12 tasks are few. Phase 1 also repeated tasks whose runs had
hit a free-tier limit; here nothing was repeated.

## What it showed

38 of 50 edits were refused, all on four tasks. Part of the cause was in the tools: `read_file` put two spaces
between the line number and the code, and the model copied them as indentation. Commit `5a782af` changes that and places
an edit whose only fault is an indentation shared by all its lines.

## Rerun of three tasks with the new edit handling

Same model, machine and limits, Cerberus `b577b9f`, one run each
([`edits1`](../autonomous-pr-fixer/results/roadmap-gptoss20b-edits1/report.md),
[`edits2`](../autonomous-pr-fixer/results/roadmap-gptoss20b-edits2/report.md)). All three were admitted on the first
attempt and pass the hidden tests.

| Task | Time | Tokens | Edits refused |
| --- | --- | --- | --- |
| textkit: camel_to_snake | 23 → 6 min | 46,463 → 25,856 | 3 of 4 → 1 of 2 |
| intervals: merge shrinks intervals | 55 → 2.5 min | 347,920 → 14,787 | 17 of 18 → 0 of 1 |
| ext boltons: backoff | 64 → 40 min | 407,236 (not fixed) → 221,123 (fixed) | 11 of 11 → 5 of 6 |

The tasks were chosen because they had gone badly, so some improvement is expected from chance alone, and the first
camel_to_snake run was slowed by tests on the same machine. That is why all 12 were run again, below.

In the boltons rerun the refused `edit_file` calls had the right words with uneven indentation or tabs, which Cerberus
does not guess at. The model sent one of them twice, because the error quoted the lines without saying that only the
indentation differed. It says so now.

## Second run: all 12 tasks with the new edit handling

Same model, settings and limits, Cerberus `5f11a20`, 25 December 2026
([`results/roadmap-gptoss20b-run2/`](../autonomous-pr-fixer/results/roadmap-gptoss20b-run2/report.md)). The tasks were split
over three cloud machines of the same kind, four each, and every task ran once.

| | First run | Second run |
| --- | --- | --- |
| Fixed | 11 of 12 | **12 of 12** (95% interval: 74% to 100%) |
| Admitted patches that pass the hidden tests | 11 of 11 | 12 of 12 |
| Edits refused | 38 of 50 | 4 of 17 |
| Tokens, all tasks | 1,298,642 | 464,950 |
| Task time added up | 242 min | 87 min |

| Task | Time, first → second | Tokens, first → second | Edits refused, second |
| --- | --- | --- | --- |
| textkit: truncate shortens text that fits | 5.0 → 4.9 min | 18,605 → 27,711 | 1 of 2 |
| textkit: slugify ignores separator | 7.3 → 3.7 min | 26,385 → 16,035 | 0 of 1 |
| textkit: camel_to_snake merges acronyms | 22.7 → 8.5 min | 46,463 → 34,133 | 1 of 2 |
| intervals: merge shrinks intervals | 54.6 → 3.4 min | 347,920 → 17,702 | 0 of 1 |
| intervals: merge out of order | 3.0 → 1.5 min | 13,877 → 14,810 | 0 of 1 |
| intervals: contains excludes end point | 3.8 → 1.3 min | 23,052 → 14,253 | 0 of 1 |
| money: split loses cents | 6.7 → 3.1 min | 27,896 → 18,322 | 0 of 1 |
| money: thousands separators | 5.3 → 3.7 min | 37,789 → 17,440 | 0 of 1 |
| money: banker's rounding | 5.3 → 2.9 min | 32,907 → 22,565 | 0 of 2 |
| ext sqlparse-332 | 31.7 → 36.8 min | 150,157 → 185,372 | 1 of 2 |
| ext boltons: backoff with factor 1.0 | 63.6 min, not fixed → 12.2 min, fixed | 407,236 → 71,044 | 1 of 2 |
| ext more-itertools: `last()` | 32.6 → 5.1 min | 166,355 → 25,563 | 0 of 1 |

What this supports, and what it does not:

- **Far fewer edits are refused**, which is what the change was for. No task ran into a limit.
- **The saving comes from four tasks**, the ones with many refused edits before. Of the other eight, five used fewer tokens and
  three used more.
- **12 against 11 is one task**, well within chance. With one run per task it does not show a higher fix rate.
- **No false admission was observed in 12 measured**; the 95% interval still reaches 26%.
- Times are less certain than tokens: tests ran on the machine during parts of the first run and not in the second.

## Limits

- The nine `v1` bugs are small, in one module, and were written by the author of Cerberus.
- Tests ran on the same machine during some tasks of the first run, which made them slower, camel_to_snake most of all.
- No admitted patch needed a second submission, so the retry after a gate refusal is still not measured with a real model.
- The sandbox image was built from an existing Python 3.11 image because the package mirror was not reachable.
