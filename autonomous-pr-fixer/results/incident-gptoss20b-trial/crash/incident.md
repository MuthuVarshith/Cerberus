# Incident trial-crash: ADMITTED

Log `crash.log` against commit `6dc1c187fc35`.

## Crashes in the log: 1

| Count | Exception | Where | First seen | Last seen |
| --- | --- | --- | --- | --- |
| 1 | `ZeroDivisionError` | `calc/rates.py:2 in percent` | 2026-12-24 07:00:02 | 2026-12-24 07:00:02 |

## Handled here

ZeroDivisionError in percent (calc/rates.py)

````text
Traceback (most recent call last):
  File "calc/report.py", line 5, in daily_report
    return [percent(r["done"], r["total"]) for r in rows]
  File "calc/rates.py", line 2, in percent
    return part / whole * 100
ZeroDivisionError: division by zero
````

Recent commits to `calc/rates.py` (a lead, not a cause):

- 6dc1c18	2026-12-24T08:43:45+00:00	base

## Outcome

ADMITTED. Cerberus admitted the patch.

The gate admitted a patch to `calc/rates.py`. This shows the reproduction test passes, not that production has recovered.

Next: Review fix.patch, then merge and deploy it the usual way. Watch the log to confirm the crash stops.
