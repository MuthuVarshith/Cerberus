# Agent evaluation roadmap-gptoss20b-run1

Dataset `phase1-v1` (12 tasks) · model `gpt-oss-20b` · prompt `p1.1` · Cerberus `e7c91651f6fc` · max attempts 3 · tool budget 50 · token budget 400000 · cost budget $1.25/task, $15.0 total.

LLM-generated patches judged by the unchanged Cerberus gate. This is not comparable with the gate benchmark
(`benchmark/reports/v1-docker.md`), which judges fixed candidate patches.

| Task | Status | Attempts | Time (s) | Cost | Tokens | Patch files | Gate results | Failure stage | Hidden check |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1-textkit-truncate-shortens-text-that-already-fits | ADMITTED | 1 | 303 | $0.0000 | 18605 | textkit/wrap.py | ADMITTED | - | True |
| v1-textkit-slugify-ignores-the-separator-argument | ADMITTED | 1 | 437 | $0.0000 | 26385 | textkit/slug.py | ADMITTED | - | True |
| v1-textkit-camel-to-snake-merges-leading-acronyms | ADMITTED | 1 | 1364 | $0.0000 | 46463 | textkit/case.py | ADMITTED | - | True |
| v1-intervals-merge-shrinks-intervals-that-contain-lat | ADMITTED | 1 | 3279 | $0.0000 | 347920 | intervals.py | ADMITTED | - | True |
| v1-intervals-merge-returns-intervals-out-of-order | ADMITTED | 1 | 182 | $0.0000 | 13877 | intervals.py | ADMITTED | - | True |
| v1-intervals-contains-excludes-the-end-point | ADMITTED | 1 | 225 | $0.0000 | 23052 | intervals.py | ADMITTED | - | True |
| v1-money-split-loses-cents | ADMITTED | 1 | 405 | $0.0000 | 27896 | money.py | ADMITTED | - | True |
| v1-money-parse-amount-rejects-thousands-separator | ADMITTED | 1 | 318 | $0.0000 | 37789 | money.py | ADMITTED | - | True |
| v1-money-parse-amount-does-not-use-banker-s-round | ADMITTED | 1 | 316 | $0.0000 | 32907 | money.py | ADMITTED | - | True |
| ext-sqlparse-332 | ADMITTED | 1 | 1902 | $0.0000 | 150157 | sqlparse/sql.py | ADMITTED | - | True |
| ext-boltons-backoff | TOKEN_LIMIT_EXCEEDED | 0 | 3815 | $0.0000 | 407236 | - | - | - | NOT_MEASURED |
| ext-moreitertools-last | ADMITTED | 1 | 1958 | $0.0000 | 166355 | more_itertools/more.py | ADMITTED | - | True |

## Metrics

```json
{
  "total_tasks": 12,
  "successful_repairs": 11,
  "failed_repairs": 1,
  "admitted_patches": 11,
  "rejected_patches": 0,
  "patch_submissions": 11,
  "fix_rate": 0.9167,
  "verified_correct_fixes": 11,
  "false_admissions": 0,
  "false_admission_rate": 0.0,
  "false_admission_measured_on": 11,
  "agent_claimed_success": 11,
  "attempts_per_task": 0.917,
  "attempts_per_successful_fix": 1,
  "median_attempts": 1.0,
  "average_repair_time": 1208.628,
  "median_repair_time": 421.05,
  "total_cost": 0.0,
  "average_cost": 0.0,
  "cost_per_successful_fix": 0.0,
  "input_tokens": 1261566,
  "output_tokens": 37076,
  "total_tokens": 1298642,
  "tool_calls": 184,
  "tool_usage": {
    "search_code": 48,
    "read_file": 45,
    "edit_file": 31,
    "run_test": 23,
    "apply_patch": 19,
    "submit_patch": 11,
    "find_symbol": 3,
    "find_references": 3,
    "git_status": 1
  },
  "invalid_patches": 0,
  "patch_application_failures": 0,
  "green_failures": 0,
  "regression_failures": 0,
  "scope_failures": 0,
  "gate_errors": 0,
  "localization_success": 11,
  "localization_measured_on": 11,
  "patch_generation_success": 11,
  "final_status_breakdown": {
    "ADMITTED": 11,
    "TOKEN_LIMIT_EXCEEDED": 1
  },
  "llm_failures": 0
}
```
