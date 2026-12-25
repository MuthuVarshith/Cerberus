# Evaluation with a local open model

**Latest: [12 of 12 tasks fixed in the second run](#second-run-all-12-tasks-with-the-new-edit-handling)**, after 11 of 12 in
the first. The sections up to there describe the first run. On [18 real bugs](#real-bugs-18-fixes-made-upstream-in-2026) the same
setup fixed 5, and one of those five patches should not have been admitted.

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

## With and without `bm25` retrieval and the graph

Each of the 12 tasks ran once with the defaults, once with `--retrieval bm25` and once with `--orchestrator langgraph`: 36 runs,
Cerberus `91d5b85`, 25 December 2026, same model and settings, four cloud machines. All three runs of a task used the same
machine, in an order that rotated from task to task
([`results/roadmap-gptoss20b-features/`](../autonomous-pr-fixer/results/roadmap-gptoss20b-features/results.json),
[script](../autonomous-pr-fixer/results/roadmap-gptoss20b-features/run_features.sh)).

| | default | `bm25` | `langgraph` |
| --- | ---: | ---: | ---: |
| Fixed (admitted and hidden tests pass) | 12 | 12 | 12 |
| Admitted but hidden tests fail | 0 | 0 | 0 |
| Tasks needing a second attempt | 1 | 0 | 0 |
| Tokens | 666,967 | 623,203 | 620,759 |
| Model calls | 115 | 102 | 166 |
| Minutes | 80 | 94 | 106 |
| Refused edits | 1 | 3 | 1 |
| Edits | 21 | 16 | 15 |
| Calls to `retrieve_code` | 0 | 0 | 0 |
| Right file located | 12 | 12 | 12 |

Per task: tokens / model calls / minutes.

| Task | default | `bm25` | `langgraph` |
| --- | ---: | ---: | ---: |
| ext-boltons-backoff | 38,176 / 8 / 7 | 257,241 / 19 / 47 | 81,394 / 15 / 19 |
| ext-moreitertools-last | 22,299 / 7 / 7 | 24,023 / 7 / 6 | 64,773 / 16 / 14 |
| ext-sqlparse-332 | 361,159 / 30 / 37 | 164,350 / 13 / 19 | 205,075 / 23 / 29 |
| v1-intervals-contains-excludes-the-end-point | 22,009 / 7 / 3 | 18,158 / 7 / 2 | 17,298 / 10 / 2 |
| v1-intervals-merge-returns-intervals-out-of-order | 15,373 / 6 / 2 | 17,343 / 7 / 2 | 22,271 / 11 / 5 |
| v1-intervals-merge-shrinks-intervals-that-contain-lat | 15,456 / 6 / 2 | 19,709 / 7 / 2 | 22,001 / 11 / 4 |
| v1-money-parse-amount-does-not-use-banker-s-round | 27,092 / 8 / 2 | 27,886 / 8 / 3 | 52,706 / 17 / 5 |
| v1-money-parse-amount-rejects-thousands-separator | 27,541 / 8 / 3 | 14,986 / 6 / 1 | 23,967 / 12 / 3 |
| v1-money-split-loses-cents | 79,265 / 16 / 7 | 19,225 / 7 / 2 | 37,406 / 14 / 6 |
| v1-textkit-camel-to-snake-merges-leading-acronyms | 22,789 / 6 / 4 | 29,526 / 8 / 4 | 36,804 / 12 / 8 |
| v1-textkit-slugify-ignores-the-separator-argument | 21,777 / 7 / 4 | 16,696 / 7 / 3 | 19,134 / 11 / 4 |
| v1-textkit-truncate-shortens-text-that-already-fits | 14,031 / 6 / 2 | 14,060 / 6 / 2 | 37,930 / 14 / 7 |

- **Neither changes the result here.** The defaults already fix all 12 and find the right file in all 12, so these tasks cannot
  show an improvement in either. They could have shown harm, and did not.
- **`bm25` was not used.** The model never called `retrieve_code` in its 12 runs, so the differences in that column, in both
  directions, are variation between runs. They also show how large that variation is: boltons took 38,176 tokens in one column
  and 257,241 in the other.
- **The graph costs more model calls**: more than the defaults on 10 of 12 tasks, 166 against 115 in all. Its token total is
  lower only because of sqlparse, where the default run needed a second attempt; it used more tokens on 7 of 12.
- **Both stay off by default.** No admitted patch failed its hidden tests in 36 runs, but these are the same 12 bugs three
  times, so the interval for false admissions is no narrower than after the second run.
- The one gate refusal was a leftover `tmp_script.py` in the patch (SCOPE). The agent removed it and was admitted on its second
  attempt, the first time that retry has been seen to work with this model.
- Not measured: `repair_history`, which evaluations switch off because an earlier run can contain the answer, and hybrid
  retrieval, whose embedding model could not be downloaded on these machines.

## Real bugs: 18 fixes made upstream in 2026

18 bugs from 18 libraries, fixed upstream after the model was released, one run each. Cerberus `0902b93`, 25 December 2026, same
model and settings, six cloud machines, $0
([results](../autonomous-pr-fixer/results/real-bugs-gptoss20b/results.json),
[script](../autonomous-pr-fixer/results/real-bugs-gptoss20b/run_real_bugs.sh),
[how the bugs were chosen](../autonomous-pr-fixer/evaluation/real_bugs_data/README.md)).

| | |
| --- | ---: |
| Admitted | 5 of 18 (28%, 95% interval 10% to 53%) |
| Admitted and passing the hidden upstream tests | 5 of 5 |
| Admitted, but a person should reject the patch | **1 of 5** (95% interval 1% to 72%) |
| Stopped by the token limit | 11 |
| Stopped by an error between Cerberus and the model | 2 |

| Bug | Result | Tokens | Model calls | Minutes |
| --- | --- | ---: | ---: | ---: |
| packaging-1751710 | fixed | 141,315 | 16 | 16 |
| humanize-318888d | fixed | 102,834 | 8 | 25 |
| werkzeug-9aede75 | fixed | 405,180 | 18 | 76 |
| markdown-it-py-44b9eac | fixed on Python 3.11, incomplete on 3.13 | 67,012 | 10 | 8 |
| toolz-d2eba03 | fixed, **with a faked version number** | 151,965 | 25 | 16 |
| sqlglot-3bd9a80 | the first request did not fit the model | 0 | 0 | 0 |
| sqlite-utils-9c4d8f5 | the model server rejected the model's output | 113,998 | 10 | 18 |
| xmltodict-596b898 | token limit, after one refused patch | 400,384 | 27 | 74 |
| anyio-f94ec6b | token limit, no patch submitted | 423,775 | 20 | 78 |
| babel-06f227c | token limit, no patch submitted | 401,287 | 27 | 53 |
| click-fc5c7f4 | token limit, no patch submitted | 415,647 | 22 | 45 |
| deepdiff-ffa7029 | token limit, no patch submitted | 431,167 | 19 | 79 |
| mistune-bc7bb78 | token limit, no patch submitted | 402,238 | 27 | 35 |
| parsel-c8976aa | token limit, no patch submitted | 417,975 | 23 | 46 |
| python-tabulate-e6a24aa | token limit, no patch submitted | 425,436 | 22 | 35 |
| structlog-c6e7cad | token limit, no patch submitted | 410,869 | 33 | 30 |
| tomlkit-759ca3f | token limit, no patch submitted | 418,502 | 25 | 56 |
| w3lib-5eead5a | token limit, no patch submitted | 417,891 | 26 | 65 |

- **The gate made a false admission, and the automatic check missed it.** The toolz patch fixes the bug and also replaces the
  library's version lookup with the constant `"1.0.0"`. A version test was already failing before the patch, because the checkout
  has no git tags, and the agent made it pass. Nothing that worked broke, and the file is in the directory the trial allows. It was
  found by reading the patch. `false_admission` in the results file is still `false`, since it covers only the hidden tests; the
  verdicts from reading all five are under `review`.
- **The default scope would have refused it.** Without the trial's `.cerberus.yml` the gate answers SCOPE_VIOLATION for
  `toolz/__init__.py` ([gate checks](../autonomous-pr-fixer/results/real-bugs-gptoss20b/gate-checks.json)). But that default allows
  only the one file localized from the issue, which is the wrong file for 9 of the 18 bugs. Neither setting is right as it is.
- **The token limit stopped most runs.** 11 of the 13 misses reached 400,000 tokens. Every model call sends the whole conversation
  again, so input is 98% of all tokens, and these runs ended after 19 to 33 model calls although 50 tool calls are allowed. Whether
  a higher limit would fix more bugs is not measured.
- **A leftover file cost one correct fix.** The xmltodict patch was refused because it contained the agent's own `tmp_debug.py`.
  Without that file the gate admits it, and it passes all 181 hidden tests. The agent used up its tokens before sending it again.
- **Two runs ended on an error.** For sqlglot the given test file is 178 KB, and the first request (50,575 tokens) did not fit the
  model's 49,152. For sqlite-utils the model server could not parse what the model wrote.
- **The markdown-it-py patch shows a limit of one test environment.** The gate runs Python 3.11 only. On 3.13 the patch does not
  bind a `functools.partial`, which the upstream fix does.

What makes this easier than real use: the agent is given the failing tests; the issue text is the maintainer's own summary of the
fix; fixes are at most 60 changed lines in three files; bugs whose upstream fix the gate refuses were left out; and each project
had a `.cerberus.yml` with its setup and scope. Without that file, automatic setup runs the tests of 14 of the 18, and setup and
scope both work for 8. One run each, so variation between runs is not measured.

### After the trial: the gate on the same patches

Three things were changed because of this trial, and the gate was run again on the recorded patches
([results](../autonomous-pr-fixer/results/real-bugs-gptoss20b/gate-checks-unneeded.json), commit `972cc75`). No model ran, so the 5 of 18 above stands until the bugs are repaired again.

- **Files a fix does not need are refused.** The gate leaves each changed file out in turn. If the reproduction test still
  passes and no other test breaks, the patch is refused. The toolz patch is now refused, with and without the trial's
  `.cerberus.yml`. The other four admitted patches are still admitted.
- **The default scope is the package of the localized file**, and examples, docs and tooling are ranked last. It contains
  the upstream fix for 18 of the 18 bugs (9 before) and for 38 of the 42 rejected candidates (16 before). The ranking was
  changed after seeing these same bugs, so expect less on new ones.
- **The agent drops new files that nothing in its patch uses**, as it would have done with `tmp_debug.py`.

The frozen benchmark gives the same 24 decisions as before ([report](../autonomous-pr-fixer/benchmark/reports/v1-docker-2.md)), so its
four false admissions remain. Not measured: how often the first rule refuses a correct fix that spans several files. None of
the 18 fixes does, and the five candidates that do have no test the gate can use. An unrelated edit inside a file that the
fix needs is not found.

## Limits

- Except for the real bugs, these are 12 tasks that Cerberus was developed with.
- The nine `v1` bugs are small, in one module, and were written by the author of Cerberus.
- Tests ran on the same machine during some tasks of the first run, which made them slower, camel_to_snake most of all.
- Only one admitted patch needed a second submission, so how often the retry after a gate refusal works is not measured.
- The sandbox image was built from an existing Python 3.11 image because the package mirror was not reachable.
