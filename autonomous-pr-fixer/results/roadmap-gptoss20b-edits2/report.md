# Agent evaluation roadmap-gptoss20b-edits2

Dataset `phase1-v1` (1 tasks) · model `gpt-oss-20b` · prompt `p1.1` · Cerberus `b577b9ff7013` · max attempts 3 · tool budget 50 · token budget 400000 · cost budget $1.25/task, $15.0 total.

LLM-generated patches judged by the unchanged Cerberus gate. This is not comparable with the gate benchmark
(`benchmark/reports/v1-docker.md`), which judges fixed candidate patches.

| Task | Status | Attempts | Time (s) | Cost | Tokens | Patch files | Gate results | Failure stage | Hidden check |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ext-boltons-backoff | ADMITTED | 1 | 2395 | $0.0000 | 221123 | boltons/iterutils.py | ADMITTED | - | True |

## Metrics

```json
{
  "total_tasks": 1,
  "successful_repairs": 1,
  "failed_repairs": 0,
  "admitted_patches": 1,
  "rejected_patches": 0,
  "patch_submissions": 1,
  "fix_rate": 1.0,
  "verified_correct_fixes": 1,
  "false_admissions": 0,
  "false_admission_rate": 0.0,
  "false_admission_measured_on": 1,
  "agent_claimed_success": 1,
  "attempts_per_task": 1,
  "attempts_per_successful_fix": 1,
  "median_attempts": 1,
  "average_repair_time": 2394.83,
  "median_repair_time": 2394.83,
  "total_cost": 0.0,
  "average_cost": 0.0,
  "cost_per_successful_fix": 0.0,
  "input_tokens": 215718,
  "output_tokens": 5405,
  "total_tokens": 221123,
  "tool_calls": 22,
  "tool_usage": {
    "read_file": 8,
    "search_code": 5,
    "edit_file": 4,
    "apply_patch": 2,
    "run_test": 2,
    "submit_patch": 1
  },
  "invalid_patches": 0,
  "patch_application_failures": 0,
  "green_failures": 0,
  "regression_failures": 0,
  "scope_failures": 0,
  "gate_errors": 0,
  "localization_success": 1,
  "localization_measured_on": 1,
  "patch_generation_success": 1,
  "final_status_breakdown": {
    "ADMITTED": 1
  },
  "llm_failures": 0
}
```
