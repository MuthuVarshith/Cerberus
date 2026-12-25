# Drafts by gpt-oss-20b, 25 December 2026

One run per alert, on the command line, with `agent incident --suggest`. The alerts were written for the trial. `shop` is a
made-up project with one bug; `sqlparse` is the real library at `df8e284`, the commit before the fix of its issue 332.

| Alert | Project | Outcome |
| --- | --- | --- |
| orders charged the full price although a 10 percent code was used | shop | right function and bug. [Repaired from this sentence](repair/incident.md) and admitted |
| columns listed under their schema name | sqlparse | right result expected, but `get_name()` is named and the bug is in `get_real_name()`, which it calls |
| p99 latency above the limit | sqlparse | before the first step existed: **an invented bug** in an example file |
| p99 latency above the limit | sqlparse | with the first step: no draft |

The first two ran before the first step was added; it answers yes for both alerts in `first_step.json`. An even earlier
wording drafted `total(items, 10)`, which has no concrete input, so the instruction now asks for values.

`first_step.json`: is something wrong in the result, or is it load, disk, network? 15 of 16 alerts right on the first and
only run. The wrong one is an HTTP 500 rate, taken for a wrong result. `first_step.py` repeats it.

## Output before the first step

```text
## discount
Draft, not checked: total([{'price':1000,'quantity':1}], 10) in shop/cart.py should return 900
Why: The conditional checks for discount_percent > 10, so a 10% discount is ignored, causing orders to be charged full price.

If that is right, run again with it as --note; correct it first if not.
exit 0 after 66s
## lineage
Draft, not checked: TokenList.get_name() in sqlparse/sql.py should return 'col' when called on an Identifier token with value 'db.schema.tbl.col'
Why: The alert reports that columns are listed under their schema name (e.g., 'schema') instead of their actual column name ('col'). The get_name() method is responsible for returning the identifier’s name; as implemented in line 368 it returns the first matching alias or real name, which currently yields the schema part for fully‑qualified identifiers. Adjusting get_name() to return the last dotted component (the real column name) would resolve the mislabeling noted in the alert.

If that is right, run again with it as --note; correct it first if not.
exit 0 after 349s
## latency
Draft, not checked: extract_table_identifiers([Identifier('orders'), Keyword('SELECT')]) in examples/extract_table_names.py should return ['orders'] and not include 'SELECT'
Why: The current implementation yields keyword token values as table names, causing incorrect table extraction and potentially extra processing leading to high latency; it should skip Keyword tokens.

If that is right, run again with it as --note; correct it first if not.
exit 0 after 322s
TRIAL DONE
```

## Slowness alert with the first step

```text
## latency
NO_SUGGESTION: The alert does not say that the code gave a wrong result: It reports latency and CPU load, not a wrong value or record.
exit 1 after 16s
TRIAL DONE
```
