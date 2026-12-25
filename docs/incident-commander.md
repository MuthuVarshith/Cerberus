# Incident commander

Turns monitoring alerts into tracked incidents, and connects a Python crash to the normal repair, gate and approval.
It is plain code around the existing agent, not a second agent. It runs inside the [GitHub App](phase-4-github.md).

It has been tested with stand-ins for GitHub, the monitoring tool and the model, not yet with a live alert. Sentry and
PagerDuty support has not been tried with a real account of either. The Sentry format was checked against the source of
Sentry 23.7.1; the PagerDuty format comes from search summaries of its documentation.

```text
alert -> incident -> triage -> GitHub issue -> reproduce (RED gate) -> repair -> gate -> /cerberus approve -> draft PR
                       \-> no crash in your code: a person says what the code should do (a model can draft it), or handles it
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
   | `auto_repair` | `true` starts a repair at once, or drafts a description when there is no crash. The default waits for a command on the issue |
   | `allow_public_issue` | `true` allows issues in a public repository. The default does not, because a traceback would be public |

2. Set `CERBERUS_SERVICES_FILE` to its path and the secret of each sender you use, then restart the App. An address
   whose secret is not set answers 404, and a wrong token or signature answers 401. Serve them over HTTPS only.

   | Sender | Address | Secret |
   | --- | --- | --- |
   | [Sentry](#sentry) | `/alerts/sentry` | `CERBERUS_SENTRY_SECRET`, the integration's client secret |
   | [PagerDuty](#pagerduty) | `/alerts/pagerduty` | `CERBERUS_PAGERDUTY_SECRET`, the webhook's signing secret |
   | [anything else](#other-tools) | `/alerts` | `CERBERUS_ALERT_TOKEN`, a long random value you choose |

## Sentry

1. In Sentry, under Settings > Developer Settings, create an internal integration. Set the webhook URL to
   `https://<your host>/alerts/sentry`, turn on "Alert Rule Action", give "Issue & Event" read access and tick the
   `issue` webhook, which reports resolved issues.
2. Copy its client secret to `CERBERUS_SENTRY_SECRET`.
3. In each issue alert rule that should open an incident, add the action that notifies this integration.
4. Name the service in the services file after the project's slug (`checkout-api` in the project's address).

Cerberus rebuilds the Python traceback from the event's stack frames, so a crash can be repaired like any other. Of the
rest it keeps the title, level, message, culprit, environment, release, time and link, not the user, request or
breadcrumbs. If the release is a full 40-character commit SHA, triage reads that commit; otherwise it reads the default
branch. Other Sentry webhooks are answered with `ignored`.

## PagerDuty

1. In PagerDuty, under Integrations > Generic Webhooks (v3), add a webhook to `https://<your host>/alerts/pagerduty` for
   the events `incident.triggered` and `incident.resolved`.
2. Copy its signing secret, which PagerDuty shows once, to `CERBERUS_PAGERDUTY_SECRET`. While you replace a secret,
   PagerDuty signs with the old and the new one, and either is accepted.
3. Name the service in the services file exactly as in PagerDuty.

A PagerDuty webhook has no traceback, so its issue is always marked "Needs a person" (see
[incidents without a crash](#incidents-without-a-crash)). To get crashes repaired, connect
the tool that has the traceback as well; the two open separate incidents. Other events, such as acknowledged or
reopened, are answered with `ignored`.

## Other tools

Send alerts to `https://<your host>/alerts` with the header `Authorization: Bearer <token>`.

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
`"status": "resolved"` with the same `dedup_key` when it is over.

## What happens to an alert

- **Same problem, one incident.** Alerts match on `dedup_key` (Alertmanager: `fingerprint`, Sentry: issue id, PagerDuty:
  incident id), else on the crash (exception type and the functions it passed through), else on the title. Repeats raise
  the count.
- **It comes back after being resolved:** a new incident opens and links the earlier one.
- **Resolved** means the monitoring tool said so or someone closed the issue. Cerberus does not check production.
  Merging the fix does not close the issue, because it is not deployed yet. When the tool reports it, a draft
  post-incident report is posted on the issue: timeline, count, repairs and pull request, and what a person has to add.
- **Limits:** 10 new incidents per service per hour, 50 alerts and 1 MB per request, and the App's limits on runs.
- **Order.** Each service has its own queue, and work in one repository runs one job at a time. An alert waits for a
  repair already running for its service or repository; other services do not.
- **A failed investigation** (GitHub down, service restarted) is tried again when the alert repeats.

## Incidents without a crash

Wrong results, missing rows or a failing check have no traceback, so nothing in the alert says what the code should do.
Such an issue is marked "Needs a person". If the cause is in the code, a maintainer can say what is wrong:

```text
/cerberus fix split_amount(10, 3) in billing/split.py should return parts that add up to 10
```

- The sentence has to name a function, class or `.py` file on the default branch, in the form `split_amount()`,
  `billing.split.split_amount` or `billing/split.py`. Otherwise the run stops before a model is called.
- The model writes a test from it, with the alert's text as background. The test must fail on the current code. If it
  passes, for instance because the code already does what you wrote, no repair starts.
- The result shows the test. **Read it before `/cerberus approve`:** the gate proves that the patch passes this test and
  breaks no other, not that the test asks for the right thing.
- Slowness, a full disk or an outage elsewhere usually cannot be put into such a test. Those stay with a person.

`agent incident --log app.log --note "..."` does the same on the command line.

### A draft from a model

If you do not know what to write, comment `/cerberus suggest`. A model reads the alert and the functions whose words match
it, and Cerberus posts one sentence for you to check, with the reason. On the command line it is
`agent incident --log app.log --suggest`.

- **The draft starts nothing.** A repair starts only when a maintainer posts the sentence, or a corrected one, as
  `/cerberus fix ...`. An alert can contain text from outside your team, so read the sentence before you post it.
- First the model decides from the alert alone whether it reports a wrong result. For slowness, load, disks or networks you
  get no draft. The sentence also has to name code the model was shown.
- With `auto_repair` on, the draft is made when the issue opens. If there is none, nothing is posted.
- The alert's text and up to 12 functions or classes go to your model provider.

Tried with `gpt-oss-20b` ([results](../autonomous-pr-fixer/results/incident-gptoss20b-suggest/README.md)): it named the
right function for one of two bugs and its caller for the other, and the first was repaired from the drafted sentence. The
first step was right for 15 of 16 made-up alerts; it took an HTTP 500 rate for a wrong result. Too few to be a rate.

Tried once with a real model: `gpt-oss-20b` wrote the test from such a sentence and repaired the small shop example made
for the trial, and the gate admitted the patch
([`results/incident-gptoss20b-trial/wrong/`](../autonomous-pr-fixer/results/incident-gptoss20b-trial/wrong/incident.md)).
One run on a made-up project shows that the path works, not how often it does.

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
