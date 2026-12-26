# Real Java and C# bugs

**Paused on 26 December 2026 at 05:00 UTC, with 3 of 12 bugs finished.** The other nine have no result yet, so no rate is given.

- **Bugs:** the 12 cases of `evaluation/real_bugs_data/cases-java-csharp.json`, one run each, with `gpt-oss-20b`.
- **Code:** `45639e0`. **Limits:** 98,304 tokens of context, 1,500,000 tokens, 3 hours, 50 tool calls, 3 submissions.
- **No hidden check:** the agent is given the project's whole test file from after the fix, so no independent tests are left
  and `hidden_check` is NOT_MEASURED. Each admitted patch is read next to the upstream fix instead; the verdict is under
  `review` in [results.json](results.json).

| Bug | Language | Result | Tokens | Model calls | Minutes |
| --- | --- | --- | ---: | ---: | ---: |
| commons-validator-6cddb3c | Java | fixed | VTOK | VCALL | VMIN |
| commons-math-e0ad6a3 | Java | fixed | MTOK | MCALL | MMIN |
| jcommander-c4fb1e9 | Java | admitted, **but breaks another case** | JTOK | JCALL | JMIN |

- **The gate made a false admission.** The JCommander patch fixes the reported bug and also ignores upper and lower case in the
  text of the enum value. For an enum with the values `m` and `M`, `M` now gives `m`. The original code and the upstream fix
  give `M`. No test in the project covers it. It was found by reading the patch and confirmed by running all three versions.
- **Not finished:** fluentassertions, yamldotnet, commons-compress, closedxml, commons-io and vavr were cut off by the pause and
  start again from the beginning. handlebars-net, anglesharp and serilog had not started.
- **Command:** `run_language_bugs.sh COMMIT MODEL CASE...`
