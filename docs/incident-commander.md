# Incident commander

Turns monitoring alerts into tracked incidents, and connects a Python crash to the normal repair, gate and approval.
It is plain code around the existing agent, not a second agent. It runs inside the [GitHub App](phase-4-github.md).

It has been tested with stand-ins for GitHub, the monitoring tool and the model, not yet with a live alert.

```text
alert -> incident -> triage -> GitHub issue -> reproduce (RED gate) -> repair -> gate -> /cerberus approve -> draft PR
                       \-> no crash in your code: the issue is marked "Needs a person"
```

It never deploys, rolls back, restarts, closes an issue, approves a patch or merges.

## Setup

1. Write a services file. It decides which repositories an alert is about; an alert cannot name one.

   ```json
   {
     "checkout-api": {"repos": ["acme/checkout"], "installation_id": 12345, "auto_repair": false}
   }
   ```

   | Field | Meaning |
   | --- | --- |
   | `repos` | up to 10. The first whose code is in the crash gets the issue; an alert without a crash goes to the first |
   | `installation_id` | the number at the end of the App installation's URL. Optional once the App has run in that repository |
   | `auto_repair` | `true` starts a repair at once. The default waits for `/cerberus fix` on the issue |
   | `allow_public_issue` | `true` allows issues in a public repository. The default does not, because a traceback would be public |

2. Set `CERBERUS_SERVICES_FILE` to its path and `CERBERUS_ALERT_TOKEN` to a long random value, then restart the App.
   Without the token, `POST /alerts` answers 404. Serve it over HTTPS only.
3. Send alerts to `https://<your host>/alerts` with the header `Authorization: Bearer <token>`.

## Sending alerts

**Grafana or Prometheus Alertmanager:** use a webhook contact point with bearer authorization. The alert needs a
`service` label (or `job`) that matches the services file. A traceback has to be in an annotation.

**Anything else:** send this format.

```json
{
  "service": "checkout-api",
  "title": "HTTP 500 rate above 5%",
  "severity": "critical",
  "status": "firing",
  "dedup_key": "checkout-500",
  "commit": "full 40-character SHA of the deployed commit",
  "details": {"log": "... log lines with the traceback ..."}
}
```

Only `service` and `title` are required. `details` can be any JSON; its text is searched for tracebacks. Send
`"status": "resolved"` with the same `dedup_key` when it is over. Sentry and PagerDuty sign their webhooks instead of
sending a bearer token, so they need a small forwarder that sends this format.

## What happens to an alert

- **Same problem, one incident.** Alerts match on `dedup_key` (Alertmanager: `fingerprint`), else on the crash (exception
  type and the functions it passed through), else on the title. Repeats raise the count.
- **It comes back after being resolved:** a new incident opens and links the earlier one.
- **Resolved** means the monitoring tool said so or someone closed the issue. Cerberus does not check production. When
  the tool reports it, a draft post-incident report is posted on the issue: timeline, count, repairs and pull request,
  and what a person has to add.
- **Limits:** 10 new incidents per service per hour, 1 MB per request, and the App's limits on runs.
- **Order.** Work in one repository runs one job at a time, so an alert waits for a repair already running there.
- **A failed investigation** (GitHub down, service restarted) is tried again when the alert repeats.

## Following incidents

```bash
python main.py agent incidents
python main.py agent incidents inc_0123456789
```

The first lists recent incidents and the second prints one report, on the machine that runs the App. Slack messages
([setup](integrations.md#slack)) name the service, severity and exception type, not the alert's text. `GET /metrics`
includes `cerberus_incidents` by status.

## Privacy

Known secret formats, secret environment values and e-mail addresses are removed before the alert is saved, posted or
sent to the model. Other personal data in an error message is not recognised. The issue shows the traceback to everyone
who can read the repository, and a repair sends the traceback to your model provider (`LLM_PROVIDER=local` keeps it
on your machine).
