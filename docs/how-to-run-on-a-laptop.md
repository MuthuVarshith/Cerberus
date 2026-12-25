# Running the CERBERUS X evaluation on one laptop (free tier, 16 GB RAM)

This is the whole evaluation path on the machine Cerberus was developed on: Windows 11, Docker
Desktop, 16 GB RAM, the free OpenRouter model in `autonomous-pr-fixer/.env`. No server is needed.
Commands run from `autonomous-pr-fixer/` unless noted.

## What each step needs

| Step | Model calls | RAM | Disk | Time (measured or derived) |
| --- | --- | --- | --- | --- |
| 1. Gate benchmark v1 (24 instances, no model) | none | < 4 GB | < 1 GB | about 4 min (median 10 s per instance, `benchmark/reports/v1-docker.md`) |
| 2. Validate the 20 remaining SWE-bench gold patches (no model) | none | one 2 GB sandbox container | a few GB of repo clones and setup images | 1 to 3.3 h at the measured 60 to 585 s per instance (`docs/how-to-run-swebench.md`) |
| 3. Agent run, k = 1, on the eligible instances | 15 to 40 requests per task | one 2 GB sandbox container | small | 50 requests/day free cap: 7.5 to 20 days for 25 tasks (less if fewer are eligible) |
| 4. Official scoring (optional, WSL) | none | 1 worker; WSL2 gets half the RAM by default (8 GB) | SWE-bench images for the instances scored; per-image size not measured yet | not measured |

The sandbox is capped at 2 GB RAM and 2 CPUs per container (`harness/docker_sandbox.py`), and runs
are sequential, so 16 GB is enough for steps 1 to 3. Docker Desktop's own memory setting must
allow at least 4 GB.

**Is SWE-bench required?** Not for Cerberus to work or to be measured. The gate benchmark (step 1)
and the repository's own agent task sets with hidden checks (`python main.py agent evaluate`, see
`docs/phase1-results.md`) already give ACR and FAR on this laptop with no SWE-bench images.
SWE-bench is only needed for a number that can be compared with published results. If you run it,
step 4 is part of it: on SWE-bench "correct" means "resolved by the official tests", so ACR and FAR
for steps 2 and 3 are only known after scoring.

**Models: free only.** The repair agent refuses any billed model by default: only OpenRouter model ids
ending in `:free` (a paid OpenRouter account is not charged for these) or the Gemini free tier run.
A billed model needs `CERBERUS_FREE_MODELS_ONLY=0`, which this guide never uses.

## 0. Once

1. Docker Desktop running; `docker image inspect cerberus-sandbox:py3.11` succeeds
   (otherwise `docker build -t cerberus-sandbox:py3.11 sandbox`).
   For JavaScript projects also `docker build -t cerberus-sandbox:node22 -f sandbox/node.Dockerfile sandbox`.
   For front-end tests in a real browser, after that one, also `docker build -t cerberus-sandbox:node22-browser -f sandbox/browser.Dockerfile sandbox`.
   For Java projects `docker build -t cerberus-sandbox:java21 -f sandbox/java.Dockerfile sandbox`, for C# projects `docker build -t cerberus-sandbox:dotnet10 -f sandbox/dotnet.Dockerfile sandbox`.
2. `python -m pip install -r requirements.lock` and `python -m pip install pandas pyarrow`.
3. `.env` has the OpenRouter key, `LLM_PROVIDER=openrouter` and a `:free` model such as
   `LLM_MODEL=poolside/laguna-s-2.1:free` (never print the key).
4. Laptop on the charger; sleep disabled while a run is going.

## 1. Gate benchmark (no model)

```
python evaluation/benchmark.py
```

## 2. Gold-patch validation (no model)

```
python evaluation/swebench_e2e.py validate
```
Already-validated instances are skipped, so the command can be stopped and re-run. The result is
`evaluation/swebench_e2e/validated-instances.jsonl`; the eligible set is every row with outcome
ADMITTED.

## 3. Pre-register, then run the agent in daily batches

Before the first task, commit a short file (for example `docs/cerberus-x/preregistration-k1.md`) with:
model id, `LLM_TEMPERATURE=0`, `LLM_SEED=7`, `--retrieval none`, the budgets in `repair/config.py`,
the instance list (the ADMITTED rows), and the analysis: ACR = admitted and correct / eligible,
FAR = admitted and incorrect / admitted, Wilson 95 % intervals, PASS / INCONCLUSIVE / BLOCKED.

First day:
```
LLM_TEMPERATURE=0 LLM_SEED=7 python -u evaluation/swebench_e2e.py run \
    --instances evaluation/swebench_e2e/validated-instances.jsonl --only-admitted \
    --experiment-id k1-baseline --retrieval none
```
Every following day, after the quota resets (00:00 UTC), the same command with `--resume`:
```
LLM_TEMPERATURE=0 LLM_SEED=7 python -u evaluation/swebench_e2e.py run \
    --instances evaluation/swebench_e2e/validated-instances.jsonl --only-admitted \
    --experiment-id k1-baseline --retrieval none --resume
```
- When the provider's daily quota runs out, the run stops with exit code 4. The interrupted task is
  logged in `results/swebench/k1-baseline/interrupted.jsonl` and **not scored**; `--resume` re-runs
  it from the start, so a quota stop never counts as a repair failure.
- `--resume` refuses to continue if the model, budgets, instance list or dataset differ from
  `config.json`: one experiment keeps one configuration.
- Finished tasks are never re-run. `results.jsonl` gains one row per task, with tokens, tool calls
  and duration, which is the first real measurement of requests and tokens per task.

## 4. Official scoring (optional, from WSL)

`swebench` imports the Unix-only `resource` module, so scoring runs in WSL (Ubuntu), not native
Windows. In WSL, with Docker Desktop's WSL integration on:
```
python3 -m venv artifacts/swebench-venv
artifacts/swebench-venv/bin/python -m pip install "swebench==4.1.0"
SWEBENCH_MIN_FREE_GB=40 python3 evaluation/swebench_e2e.py score --experiment-id k1-baseline --workers 1
```
`SWEBENCH_MIN_FREE_GB` lowers the 120 GB guard, which is the swebench guidance for the full
benchmark; 40 GB is an assumption for at most 25 instances from 6 repositories, not a measurement.
Check `docker system df` after scoring and record the real figure. `docker image prune` frees the
space afterwards.
