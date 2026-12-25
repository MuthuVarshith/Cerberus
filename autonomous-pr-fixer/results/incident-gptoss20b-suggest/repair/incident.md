# Incident trial-drafted: ADMITTED

Log `discount.log` against commit `6142c5b175c0`.

## Crashes in the log: 0


## Handled here

total([{'price':1000,'quantity':1}], 10) in shop/cart.py should return 900

````text
2026-12-24 07:10:00 WARN reconciliation: 41 orders were charged the full price although a 10 percent code was used
````

## Outcome

ADMITTED. Cerberus admitted the patch.

The gate admitted a patch to `shop/cart.py`. This shows the reproduction test passes, not that production has recovered.

Next: Review fix.patch, then merge and deploy it the usual way. Watch the log to confirm the problem stops.
