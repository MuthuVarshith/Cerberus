# Second run of the 18 real bugs

Written before the runs started. Results are added to this directory when all machines have finished.

- **Bugs:** all 18 cases of `evaluation/real_bugs_data/cases.json`, one run each, with `gpt-oss-20b`. Four of them
  (toolz, markdown-it-py, packaging, humanize) also with NVIDIA's `Nemotron 3 Nano 4B` (8-bit), the only NVIDIA model
  found that fits a 15 GB machine. The larger ones start at 19 GB. Those four are bugs that `gpt-oss-20b` fixed quickly in the
  first run, so they show whether the smaller model can do the work at all, not which model is better.
- **Code:** `c0c4979`: files a fix does not need are refused, the default scope is the package, and the agent leaves out unused new files.
  Each case still has a generated `.cerberus.yml` with its setup and scope, as in the first run.
- **Limits against the first run:** 1,500,000 tokens instead of 400,000, 98,304 tokens of context instead of 49,152 and
  3 hours instead of 90 minutes. The context had to grow too: the longest conversations were close to filling it. Its cache is
  8-bit so that it fits in memory. The limit of 50 tool calls and 3 submissions is unchanged.
- **What it can show:** code and limits changed together, so a difference cannot be credited to one of them.
- **Command:** `run_real_bugs_2.sh COMMIT MODEL CASE...`, on ten cloud machines.

## What happened

The run was stopped on 26 December 2026, before four of the bugs had a result: the 8-bit cache made the model slower
([measurement](../real-bugs-run3/cache-speed.txt)), and most runs ended on the time limit. All 18 bugs run again in the
[third run](../real-bugs-run3/README.md), so use this one only for what the patches show. Everything below is from
[results.json](results.json).

| `gpt-oss-20b` | |
| --- | ---: |
| Bugs with a result | 14 of 18 |
| Admitted | 4 of 14 |
| Admitted and passing the hidden upstream tests | 4 of 4 |
| Admitted, but a person should reject the patch | 0 of 4 (95% interval 0% to 60%) |

| Bug | Result | Tokens | Model calls | Minutes |
| --- | --- | ---: | ---: | ---: |
| deepdiff-ffa7029 | fixed | 97,427 | 10 | 88 |
| humanize-318888d | fixed | 64,236 | 6 | 125 |
| packaging-1751710 | fixed, with one duplicated line | 45,481 | 7 | 31 |
| structlog-c6e7cad | fixed, but written so that a reviewer would ask for changes | 607,863 | 44 | 227 |
| toolz-d2eba03 | the gate refused all three patches: SCOPE_VIOLATION | 438,715 | 44 | 77 |
| w3lib-5eead5a | the model server returned an error | 168,386 | 19 | 48 |
| anyio-f94ec6b | time limit | 272,650 | 20 | 188 |
| click-fc5c7f4 | time limit | 634,932 | 31 | 180 |
| markdown-it-py-44b9eac | time limit | 531,733 | 33 | 208 |
| mistune-bc7bb78 | time limit | 399,588 | 30 | 188 |
| python-tabulate-e6a24aa | time limit | 948,472 | 34 | 181 |
| sqlite-utils-9c4d8f5 | time limit | 371,564 | 21 | 194 |
| werkzeug-9aede75 | time limit | 163,392 | 11 | 254 |
| xmltodict-596b898 | time limit, on an unusually slow machine | 259,002 | 22 | 248 |
| babel, parsel, sqlglot, tomlkit | not measured | | | |

The time limit is checked between model calls, so a run can go past three hours. Five runs were interrupted by a restart of
their machine and started again from the beginning (`interrupted` in the results file).

| `Nemotron 3 Nano 4B` | Result | Tokens | Model calls | Minutes |
| --- | --- | ---: | ---: | ---: |
| humanize-318888d | fixed | 181,892 | 14 | 52 |
| packaging-1751710 | fixed | 57,749 | 7 | 11 |
| toolz-d2eba03 | admitted, **but only half fixed** | 14,675 | 4 | 3 |
| markdown-it-py-44b9eac | the gate refused all three patches: GREEN_NOT_REACHED | 239,566 | 23 | 28 |

- **The gate made a false admission here: 1 of 3** (95% interval 1% to 91%). The toolz patch returns early for an empty list.
  An empty iterator or generator still raises `StopIteration`, which the upstream fix prevents. For the empty case, the reproduction
  test and the hidden tests only use a list, so neither shows it. It was found by reading the patch and confirmed by running both
  versions in the sandbox.
- **The 4B model can do this work at all.** It ran on four bugs where a `gpt-oss-20b` patch had
  already been admitted in the first run, so this says nothing
  about other bugs or about which model is better.
- The verdict on each admitted patch, from reading it next to the upstream fix, is under `review` in the results file.
