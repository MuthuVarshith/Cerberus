# Incident trial-wrong: ADMITTED

Log `wrong.log` against commit `6142c5b175c0`.

## Crashes in the log: 0


## Handled here

total() in shop/cart.py should apply a 10 percent discount: 1000 cents with discount_percent=10 should be 900

````text
2026-12-24 07:10:00 WARN reconciliation: 41 orders were charged the full price although a 10 percent code was used
````

## Outcome

ADMITTED. Cerberus admitted the patch.

The gate admitted a patch to `shop/cart.py`. This shows the reproduction test passes, not that production has recovered.

Next: Review fix.patch, then merge and deploy it the usual way. Watch the log to confirm the crash stops.
