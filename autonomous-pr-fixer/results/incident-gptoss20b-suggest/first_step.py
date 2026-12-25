"""The first step of `--suggest` on 16 made-up alerts: does the alert say that a program gave a wrong result?

    LLM_PROVIDER=local LLM_MODEL=gpt-oss-20b python results/incident-gptoss20b-suggest/first_step.py OUT.json
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from repair.config import RepairConfig  # noqa: E402
from repair.incident.describe import reports_wrong_result  # noqa: E402
from repair.llm.provider import create_model, require_free_model  # noqa: E402

ALERTS = [
    (True, "WARN reconciliation: 41 orders were charged the full price although a 10 percent code was used"),
    (True, "lineage report: 312 columns are listed under their schema name instead of their own name"),
    (True, "Data check failed: 18 invoices have a total that differs from the sum of their lines by 1 cent"),
    (True, "nightly export: 1,204 rows expected, 1,190 written, job finished with status OK"),
    (True, "Duplicate welcome e-mails: 87 users received the same message twice today"),
    (True, "Search quality check: query 'blue shirt' returns archived products on page 1"),
    (True, "Calendar sync: events on 31 March show one hour early for users in Berlin"),
    (True, "Slug check: 9 new articles have an empty URL slug"),
    (False, "WARN checkout p99 latency 2.7s, above the 2s limit for 10 minutes; CPU 96%"),
    (False, "Disk usage on db-2 is 91%, above the 85% threshold"),
    (False, "HTTP 500 rate on /api/orders is 6.2% (threshold 5%) over the last 10 minutes"),
    (False, "payments-gateway.example.com: connection timed out, 14 of 20 probes failed"),
    (False, "Pod rates-api-7c9 restarted 5 times in 15 minutes, last state OOMKilled"),
    (False, "Kafka consumer lag for group billing is 48,000 messages and rising"),
    (False, "TLS certificate for shop.example.com expires in 6 days"),
    (False, "Nightly export took 3h 12m, usually 40 minutes"),
]


def main() -> None:
    config = RepairConfig.from_env()
    require_free_model(config.provider, config.model)
    model = create_model(config.provider, config.model, config.effort, config.server_fallbacks, config.min_seconds_between_calls)
    rows = []
    for expected, alert in ALERTS:
        start = time.time()
        answer, why = reports_wrong_result(alert, model, config.max_output_tokens)
        rows.append({"alert": alert, "expected": expected, "answer": answer, "why": why, "seconds": round(time.time() - start, 1)})
        print("ok   " if answer == expected else "WRONG", expected, answer, alert[:70], flush=True)
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump({"model": config.model, "right": sum(r["answer"] == r["expected"] for r in rows), "of": len(rows), "rows": rows}, f, indent=1)


if __name__ == "__main__":
    main()
