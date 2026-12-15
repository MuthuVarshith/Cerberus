#!/usr/bin/env python3
"""
Measured cost/time inputs and the baseline-run projection (CERBERUS X, Phase 0).

Reads ONLY files committed on upgrade/final @ 053e381 (run from the repository root):
  autonomous-pr-fixer/benchmark/reports/v1-docker-results.json      gate-only, fixed patches
  autonomous-pr-fixer/evaluation/external/results.json              gate-only, upstream bugs
  autonomous-pr-fixer/evaluation/swebench_e2e/validated-instances.jsonl  gold patch through gate
  docs/phase1-results.md   "Results per task" table (real models, free tier)
  docs/how-to-run-live.md  "Results so far" table (real model, free tier)
No run.json / agent_run.json / task-results files are committed, so requests per task and the
input/output token split are NOT measured here; the projection says so instead of guessing.

Prices: Anthropic pricing page https://platform.claude.com/docs/en/about-claude/pricing
(fetched 2026-12-14, base input / output USD per million tokens); the same claude-sonnet-5-5
price is in autonomous-pr-fixer/repair/llm/provider.py PRICES_PER_MTOK.
Run:  python docs/cerberus-x/cost_time_estimate.py
"""
from __future__ import annotations

import json
import math
import os
import re
import statistics as st

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
P = lambda *a: os.path.join(ROOT, *a)  # noqa: E731

PRICES = {  # USD per MTok (input, output), pricing page fetched 2026-12-14
    "claude-sonnet-5-5": (2.00, 10.00),
    # Haiku 5.5 is $0.10/$0.50 for prompts <=100k tokens and $0.50/$2.50 above; the ceiling uses the higher.
    "claude-haiku-5-5 (prompts >100k tok price)": (0.50, 2.50),
    "claude-opus-5-5": (4.00, 20.00),
}
FREE_REQUESTS_PER_DAY = 50          # docs/how-to-run-live.md "~50 requests/day"; phase1-results.md "(50 requests)"
REQUESTS_PER_TASK = (15, 40)        # docs/how-to-run-live.md "One task can use 15-40 requests" (stated, not measured here)
TOKEN_CAP = 400_000                 # repair/config.py max_agent_tokens default
COST_CAP = 1.25                     # repair/config.py max_cost_per_task default (only for priced models)
MAX_ATTEMPTS = 3                    # repair/config.py max_attempts default (gate submissions)
N = 25


def q(xs):
    xs = sorted(xs)
    return f"n={len(xs)} min={xs[0]:g} median={st.median(xs):g} max={xs[-1]:g} sum={sum(xs):g}"


def md_table(path: str, header_start: str):
    lines = open(path, encoding="utf-8").read().splitlines()
    i = next(k for k, l in enumerate(lines) if l.startswith(header_start))
    head = [c.strip() for c in lines[i].strip("|").split("|")]
    rows = []
    for l in lines[i + 2:]:
        if not l.startswith("|"):
            break
        rows.append(dict(zip(head, [c.strip() for c in l.strip("|").split("|")])))
    return rows


def num(s: str):
    s = s.replace(",", "").replace("*", "").strip()
    m = re.match(r"^(\d+(?:\.\d+)?)", s)
    return float(m.group(1)) if m else None


def main() -> int:
    print("== 1. Gate-only wall time (no model), committed result files")
    v1 = json.load(open(P("autonomous-pr-fixer/benchmark/reports/v1-docker-results.json")))["instances"]
    print("  v1 benchmark, Docker, per instance (s):", q([r["wall_time_sec"] for r in v1]))
    ext = json.load(open(P("autonomous-pr-fixer/evaluation/external/results.json")))
    print("  external repos, Docker, per variant (s):", q([r["wall_sec"] for r in ext]))
    val = [json.loads(l) for l in open(P("autonomous-pr-fixer/evaluation/swebench_e2e/validated-instances.jsonl"))]
    for r in val:
        print(f"  SWE-bench gold validation {r['instance_id']:<28} {r['outcome']:<9} {r['wall_sec']:>6} s")
    gate = [r["wall_sec"] for r in val]
    print("  SWE-bench gold validation (s):", q(gate),
          f"| ADMITTED {sum(r['outcome'] == 'ADMITTED' for r in val)}/{len(val)}")

    print("\n== 2. Real-model agent runs (free tier), from doc tables")
    rows = md_table(P("docs/phase1-results.md"), "| Task | Model |")
    valid = [r for r in rows if num(r.get("Tokens", "") or "") is not None]
    print(f"  phase1-results.md: {len(rows)} rows, {len(valid)} with numbers")
    print("    tool calls:", q([num(r["Tool calls"]) for r in valid]))
    print("    tokens    :", q([num(r["Tokens"]) for r in valid]))
    print("    minutes   :", q([num(r["Time"]) for r in valid]))
    live = md_table(P("docs/how-to-run-live.md"), "| task | status |")
    for r in live:
        print(f"  how-to-run-live.md {r['task']:<24} {r['status']:<34} tool_calls={r['tool calls']:>3} tokens={r['tokens']}")
    print("  model requests per task: NOT MEASURED in committed files (agent_run.json llm_calls not committed);"
          f" docs state {REQUESTS_PER_TASK[0]}-{REQUESTS_PER_TASK[1]}")
    print("  input/output token split: NOT MEASURED in committed files")

    print("\n== 3. Projection: baseline on the 25-instance subset, ONE arm")
    for k in (1, 3):
        tasks = N * k
        print(f"\n  k={k}: {tasks} tasks")
        for r in REQUESTS_PER_TASK:
            ideal = tasks * r / FREE_REQUESTS_PER_DAY
            per_day = FREE_REQUESTS_PER_DAY // r
            packed = math.ceil(tasks / per_day)
            print(f"    free tier, {r} req/task: {tasks * r} requests -> {ideal:.1f} days if requests carry over; "
                  f"{packed} days if a task must finish within one day's quota ({per_day} task(s)/day)")
        for model, (pin, pout) in PRICES.items():
            floor_all_input = pin * TOKEN_CAP / 1e6
            ceil_tokens_all_output = pout * TOKEN_CAP / 1e6
            capped = model == "claude-sonnet-5-5"
            per_task_ceiling = min(COST_CAP, ceil_tokens_all_output) if capped else ceil_tokens_all_output
            print(f"    paid {model}: per task <= ${per_task_ceiling:.2f} at the {TOKEN_CAP:,}-token budget "
                  f"({'cost cap $1.25 enforced' if capped else 'NO cost cap: model not in PRICES_PER_MTOK'}; "
                  f"plus at most one call of overshoot); all-input floor at the cap ${floor_all_input:.2f}"
                  f" -> {tasks} tasks <= ${tasks * per_task_ceiling:,.2f}")
        for label, t in (("phase1 laguna median, docs/phase1-results.md per-model table", 64_784),
                         ("boltons live run, docs/how-to-run-live.md", 134_592)):
            print(f"    sonnet-5-5 if every task used {t:,} tokens ({label}): total for {tasks} tasks "
                  f"${tasks * t * 2 / 1e6:,.2f} (all input) .. ${tasks * t * 10 / 1e6:,.2f} (all output)"
                  " -- split unmeasured; tokens came from another model's tokenizer")
        lo_h = tasks * min(gate) / 3600
        hi_h = tasks * MAX_ATTEMPTS * max(gate) / 3600
        print(f"    gate time alone: {lo_h:.1f} h (1 submission x fastest gold run) .. {hi_h:.1f} h "
              f"({MAX_ATTEMPTS} submissions x slowest gold run); model latency on a paid key: NOT MEASURED")
    print("\n  A paired baseline-vs-treatment comparison needs both arms: double every figure above.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
