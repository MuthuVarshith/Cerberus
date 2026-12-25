# Agent evaluation roadmap-gptoss20b-run2

Dataset `phase1-v1` (12 tasks) · model `gpt-oss-20b` · prompt `p1.1` · Cerberus `5f11a2003516` · max attempts 3 · tool budget 50 · token budget 400000 · cost budget $1.25/task, $15.0 total.

LLM-generated patches judged by the unchanged Cerberus gate. This is not comparable with the gate benchmark
(`benchmark/reports/v1-docker.md`), which judges fixed candidate patches.

| Task | Status | Attempts | Time (s) | Cost | Tokens | Patch files | Gate results | Failure stage | Hidden check |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1-textkit-truncate-shortens-text-that-already-fits | ADMITTED | 1 | 296 | $0.0000 | 27711 | textkit/wrap.py | ADMITTED | - | True |
| v1-textkit-slugify-ignores-the-separator-argument | ADMITTED | 1 | 224 | $0.0000 | 16035 | textkit/slug.py | ADMITTED | - | True |
| v1-textkit-camel-to-snake-merges-leading-acronyms | ADMITTED | 1 | 512 | $0.0000 | 34133 | textkit/case.py | ADMITTED | - | True |
| v1-intervals-merge-shrinks-intervals-that-contain-lat | ADMITTED | 1 | 206 | $0.0000 | 17702 | intervals.py | ADMITTED | - | True |
| v1-intervals-merge-returns-intervals-out-of-order | ADMITTED | 1 | 91 | $0.0000 | 14810 | intervals.py | ADMITTED | - | True |
| v1-intervals-contains-excludes-the-end-point | ADMITTED | 1 | 79 | $0.0000 | 14253 | intervals.py | ADMITTED | - | True |
| v1-money-split-loses-cents | ADMITTED | 1 | 187 | $0.0000 | 18322 | money.py | ADMITTED | - | True |
| v1-money-parse-amount-rejects-thousands-separator | ADMITTED | 1 | 219 | $0.0000 | 17440 | money.py | ADMITTED | - | True |
| v1-money-parse-amount-does-not-use-banker-s-round | ADMITTED | 1 | 171 | $0.0000 | 22565 | money.py | ADMITTED | - | True |
| ext-sqlparse-332 | ADMITTED | 1 | 2208 | $0.0000 | 185372 | sqlparse/sql.py | ADMITTED | - | True |
| ext-boltons-backoff | ADMITTED | 1 | 732 | $0.0000 | 71044 | boltons/iterutils.py | ADMITTED | - | True |
| ext-moreitertools-last | ADMITTED | 1 | 304 | $0.0000 | 25563 | more_itertools/more.py | ADMITTED | - | True |

## Metrics

```json
{
  "total_tasks": 12,
  "successful_repairs": 12,
  "failed_repairs": 0,
  "admitted_patches": 12,
  "rejected_patches": 0,
  "patch_submissions": 12,
  "fix_rate": 1.0,
  "verified_correct_fixes": 12,
  "false_admissions": 0,
  "false_admission_rate": 0.0,
  "false_admission_measured_on": 12,
  "agent_claimed_success": 12,
  "attempts_per_task": 1,
  "attempts_per_successful_fix": 1,
  "median_attempts": 1.0,
  "average_repair_time": 435.85,
  "median_repair_time": 221.82,
  "total_cost": 0.0,
  "average_cost": 0.0,
  "cost_per_successful_fix": 0.0,
  "input_tokens": 452954,
  "output_tokens": 11996,
  "total_tokens": 464950,
  "tool_calls": 93,
  "tool_usage": {
    "run_test": 25,
    "read_file": 20,
    "search_code": 19,
    "edit_file": 17,
    "submit_patch": 12
  },
  "invalid_patches": 0,
  "patch_application_failures": 0,
  "green_failures": 0,
  "regression_failures": 0,
  "scope_failures": 0,
  "gate_errors": 0,
  "localization_success": 12,
  "localization_measured_on": 12,
  "patch_generation_success": 12,
  "final_status_breakdown": {
    "ADMITTED": 12
  },
  "llm_failures": 0
}
```
