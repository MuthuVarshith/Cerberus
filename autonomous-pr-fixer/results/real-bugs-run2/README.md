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
