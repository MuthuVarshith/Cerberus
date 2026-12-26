# Third run of the 18 real bugs

Written before the runs started. Results are added to this directory when all machines have finished.

- **Why:** the second run (`results/real-bugs-run2`) kept the model's context cache in 8 bits to save memory. That made the
  model slower the longer a conversation got, and most of its unfixed bugs ended on the time limit. `cache-speed.txt` has the
  measurement, one run per setting on one machine: a prompt of 7,221 tokens took 247 seconds with the default 16-bit cache and
  505 seconds with the 8-bit one. The last 512 tokens took 20 and 63 seconds.
- **What changed:** that setting, and with it `-fa on` (flash attention), which had been set together with the 8-bit cache. The
  measurement compares the two pairs. Bugs, code under test (`c0c4979`), model (`gpt-oss-20b`), context (98,304 tokens) and
  limits (1,500,000 tokens, 3 hours, 50 tool calls, 3 submissions) are those of the second run.
- **All 18 bugs run again,** including those the second run fixed. Repeating only the failures would favour the new result.
- **The second run was stopped** when this was found. Its finished results are reported with it, the rest as not measured.
- **Command:** `run_real_bugs_3.sh COMMIT MODEL CASE...`

The Java and C# trial (`results/real-bugs-java-csharp`) uses the 16-bit cache too. Its first starts, with the 8-bit cache,
were stopped, and every case starts again from the beginning.

**Paused on 26 December 2026 at 05:00 UTC.** No bug had finished: babel, parsel, anyio and xmltodict were cut off after one to
two hours and start again from the beginning. The other 14 had not started.
