# Integrations and monitoring

All of these are off until configured. None can admit a patch, approve one or merge.

Tests use stand-ins for Slack, Jira and MCP clients. No real Slack workspace, Jira site or MCP client has been used
with this code yet.

## Slack

Set `SLACK_WEBHOOK_URL` to a Slack [incoming webhook](https://api.slack.com/messaging/webhooks) on the machine that
runs the GitHub App. Cerberus posts when an issue repair is admitted, refused or fails, and when a pull request is
opened. Messages carry the repository, issue number, run id, attempts and cost: no code, issue text or patch.

It is one-way. Approval stays in GitHub, where Cerberus checks that the person has write access.

## Jira

Set `JIRA_BASE_URL` (`https://<site>.atlassian.net`), `JIRA_EMAIL` and `JIRA_API_TOKEN`, then from
`autonomous-pr-fixer/`:

```bash
python main.py agent run --repo ./target-repo --jira SHOP-123
```

The title and description come from the issue. The description needs a Python code block with a `def test_...`
reproduction test; otherwise pass one with `--repro-test`. `--jira-comment` also posts the result on the issue,
where everyone who can see the issue can read it.

## MCP

Cerberus can be a tool for another coding agent: that agent writes the patch and the gate judges it. For Claude Code,
from `autonomous-pr-fixer/`:

```bash
claude mcp add cerberus -- python "$PWD/main.py" agent mcp --root /path/to/your/repositories
```

| Tool | Does |
| --- | --- |
| `verify_patch` | runs the full gate on a diff and returns ADMITTED or the refusal |
| `run_stats` | success rate, cost per fix and attempts over saved runs |
| `get_run` | outcome of one saved run |

Only repositories inside `--root` are accepted. A gate run can take minutes, so raise the client's tool timeout if it
gives up early (`MCP_TOOL_TIMEOUT` in Claude Code, in milliseconds).

## Monitoring

| Endpoint | Answers |
| --- | --- |
| `GET /health` | the process is up |
| `GET /ready` | the App is configured and its run store answers; 503 otherwise |
| `POST /alerts` | alerts from monitoring tools, when `CERBERUS_ALERT_TOKEN` is set ([guide](incident-commander.md)) |
| `POST /alerts/sentry`, `POST /alerts/pagerduty` | signed webhooks from those tools, when their secret is set |
| `GET /metrics` | Prometheus text, when `CERBERUS_METRICS_TOKEN` is set and sent as a bearer token; 404 without the variable |

The metrics cover runs by state, queue wait, run time, repairs finished and admitted, attempts, known cost and the
number of repairs with unknown cost. They contain no repository, issue or user names. Useful alerts:
`cerberus_oldest_active_run_seconds` above `CERBERUS_RUN_TIMEOUT_SECONDS` (a stuck run), and `/ready` failing.
Totals restart if the run store is deleted. Repairs from before this version have no attempts or cost recorded, so
they count as unknown cost.

For runs started from the command line:

```bash
python main.py agent stats
```

It reads `artifacts/repair/`, leaves out the scripted demo, and reports success rate with a 95% interval, cost per
fix and attempts, overall and per model. It cannot report false admissions, because everyday runs have no hidden
check.
