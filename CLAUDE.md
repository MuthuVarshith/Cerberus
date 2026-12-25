# Cerberus

A verification gate for bug-fix patches, plus the repair agent and GitHub App around it. The code is in
`autonomous-pr-fixer/`; run every command below from there.

## Commands

- One test file: `python -m pytest -q tests/test_repair_unit.py`. Run the files your change touches; the full
  suite is slow, and CI runs it on every push.
- Lint, as CI runs it: `python -m ruff check repair/retrieval evaluation/localization tests/test_retrieval_phase2.py tests/test_retrieve_tool.py`
- Types, as CI runs it: `python -m mypy repair/retrieval evaluation/localization`
- Ruff and mypy report many old problems outside those paths. Leave them unless they are the task.

## Decisions

- Free models only. `CERBERUS_FREE_MODELS_ONLY` stays unset, and new code that calls a model goes through
  `require_free_model` in `repair/llm/provider.py`.
- Every reported number comes from a run and names its file. Write "not measured" where there is no run.
  No false admissions observed is not a zero false-admission rate; give the count and the interval.
- The gate decides and the agent proposes. Nothing outside the gate may admit a patch.
- Code from a target repository runs only in the Docker sandbox. `--unsafe-local-sandbox` is for trusted fixtures.
- A new agent, service or dependency needs a measurement that shows it is needed.
- Before you choose or name a version of a library, model or tool, look up the current one (package registry, official
  docs). Remembered versions are out of date.
- `benchmark/instances`, `templates` and `hidden` are frozen by `MANIFEST.json`. New cases go in a new version.
- A wording change in `repair/prompts.py` or `repair/orchestration/prompts.py` bumps the version constant there,
  because experiments record it.

## Easy to get wrong

- `github/` is this project's GitHub App package, not the PyGithub library.
- `agents/llm_*.py` is the older single-prompt path (`--use-llm`). The current repair agent is `repair/`.
- `docs/cerberus-current-architecture.md`, `docs/final-notes.md` and `CERBERUS_PROGRESS.md` are history.
