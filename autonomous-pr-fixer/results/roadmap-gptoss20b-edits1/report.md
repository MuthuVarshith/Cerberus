# Agent evaluation roadmap-gptoss20b-edits1

Dataset `phase1-v1` (2 tasks) · model `gpt-oss-20b` · prompt `p1.1` · Cerberus `b577b9ff7013` · max attempts 3 · tool budget 50 · token budget 400000 · cost budget $1.25/task, $15.0 total.

LLM-generated patches judged by the unchanged Cerberus gate. This is not comparable with the gate benchmark
(`benchmark/reports/v1-docker.md`), which judges fixed candidate patches.

| Task | Status | Attempts | Time (s) | Cost | Tokens | Patch files | Gate results | Failure stage | Hidden check |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1-textkit-camel-to-snake-merges-leading-acronyms | ADMITTED | 1 | 354 | $0.0000 | 25856 | textkit/case.py | ADMITTED | - | True |
| v1-intervals-merge-shrinks-intervals-that-contain-lat | ADMITTED | 1 | 149 | $0.0000 | 14787 | intervals.py | ADMITTED | - | True |

## Metrics

```json
{
  "total_tasks": 2,
  "successful_repairs": 2,
  "failed_repairs": 0,
  "admitted_patches": 2,
  "rejected_patches": 0,
  "patch_submissions": 2,
  "fix_rate": 1.0,
  "verified_correct_fixes": 2,
  "false_admissions": 0,
  "false_admission_rate": 0.0,
  "false_admission_measured_on": 2,
  "agent_claimed_success": 2,
  "attempts_per_task": 1,
  "attempts_per_successful_fix": 1,
  "median_attempts": 1.0,
  "average_repair_time": 251.145,
  "median_repair_time": 251.145,
  "total_cost": 0.0,
  "average_cost": 0.0,
  "cost_per_successful_fix": 0.0,
  "input_tokens": 38945,
  "output_tokens": 1698,
  "total_tokens": 40643,
  "tool_calls": 14,
  "tool_usage": {
    "run_test": 4,
    "read_file": 3,
    "edit_file": 3,
    "search_code": 2,
    "submit_patch": 2
  },
  "invalid_patches": 0,
  "patch_application_failures": 0,
  "green_failures": 0,
  "regression_failures": 0,
  "scope_failures": 0,
  "gate_errors": 0,
  "localization_success": 2,
  "localization_measured_on": 2,
  "patch_generation_success": 2,
  "final_status_breakdown": {
    "ADMITTED": 2
  },
  "llm_failures": 0
}
```
