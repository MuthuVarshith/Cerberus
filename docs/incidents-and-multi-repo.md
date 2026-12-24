# Production crashes and several repositories

Both commands reuse the existing repair agent and gate. They add no agent, service or dependency, and neither can
deploy, roll back, publish or merge. They have been tested with a scripted model and a small fixture repository, not
yet with a real model or a real production log.

## Crash logs

```bash
python main.py agent incident --repo ./service --log ./service.log --base <deployed commit>
python main.py agent incident --repo ./service --log ./service.log --triage-only
```

1. **Triage** (no model, no repository code runs). Finds Python tracebacks in plain, prefixed or JSON-lines logs,
   groups those with the same exception and the same path through your code, and counts them. It lists the recent
   commits to the crashing file as a lead, and says so when the crashing line differs at the commit you gave, which
   usually means the log comes from another version.
2. **Reproduce.** For the most frequent crash in your code, a model writes a test. It is kept only if the RED gate
   accepts it: it must fail three times on the unchanged code, for the reported reason.
3. **Repair.** The normal agent and gate.
4. **Report.** `artifacts/incident/<run id>/incident.md` and `incident.json`, plus `fix.patch` when admitted.

| Status | Meaning |
| --- | --- |
| `TRIAGED` | stopped after step 1, as asked |
| `NO_REPOSITORY_CRASH` | no complete Python traceback passes through this repository |
| `NOT_REPRODUCED` | no test passed the RED gate; nothing was repaired |
| `ADMITTED` | the gate admitted a patch. Production still has to be fixed by deploying it |
| anything else | the repair ended without an admitted patch; see `repair/` in the run directory |

**What reaches the model:** the traceback of the chosen crash, not the log. Known secret formats, the values of secret
environment variables and e-mail addresses are removed first. Other personal data in an exception message is not
recognised, so read the `--triage-only` report first if your logs may contain it, and check your provider's data terms.

**What it does not handle:** outages without a Python traceback (latency, memory, network, configuration), other
languages, and any action in production. Those have no check comparable to the gate yet. For live alerts, see the
[incident commander](incident-commander.md).

## Several repositories

```bash
python main.py agent multi ./change-set.json
```

```json
{
  "name": "reject negative quantities",
  "tasks": [
    {"id": "api", "repo": "../api", "title": "Negative quantity is accepted", "body": "orders.create(-1) should raise ValueError",
     "reproduction_test": "tests/api_test.py"},
    {"id": "worker", "repo": "../worker", "title": "Negative quantity crashes the worker",
     "reproduction_test": "tests/worker_test.py", "patch": "worker.diff", "base": "main"}
  ]
}
```

Paths are relative to the manifest. A task with `patch` is only verified, which needs no model; without it the agent
writes the patch. The whole manifest is checked before anything runs. Repositories run one after another, which suits
a laptop and free-tier rate limits. When the model stops answering or `MAX_EVALUATION_COST` is reached, the remaining
repairs are skipped and the remaining verifications still run.

The set is admitted (exit code 0) only when every repository is. **This does not show that the patches work together:**
each gate run uses the other repositories as they are installed today. If one change depends on another, release the
first, update the dependency, and verify the second against it.

Results are in `artifacts/multi/<run id>/`: `summary.json` and one `.patch` per admitted task. Pull requests are not
opened from here.
