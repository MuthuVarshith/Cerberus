# Cerberus — `autonomous-pr-fixer`

This directory contains the implementation. Documentation lives in the [repository root README](../README.md);
[`CERBERUS_PROGRESS.md`](../CERBERUS_PROGRESS.md) is the history of the verification-gate work.

Quick start (Python 3.11+):

```bash
python -m pip install -r requirements.lock
python -m pytest -q
python main.py --demo
```

| Path | Contents |
| :--- | :--- |
| `main.py` | CLI and pipeline orchestration |
| `agents/` | triage, reproduction, localization, patch loop, regression, repo setup, model generators |
| `harness/` | sandbox, pipeline state machine, admission controller, diff utilities, run artifacts, config |
| `retrieval/` | Python AST index and lexical search |
| `repair/` | repair agent: tools, model adapters, bounded loop, LangGraph orchestrator, bug videos |
| `github/` | GitHub App: webhook, issue-triggered repair, Check Runs, PR publishing |
| `examples/` | `rate_calculator` demo fixture; preserved VoteVault scenario |
| `benchmark/` | frozen instances, templates, hidden tests, manifest and reports |
| `evaluation/` | gate smoke scenarios and metrics reporter |
| `tests/` | automated tests |
| `artifacts/` | `run.json` per run (git-ignored) |
