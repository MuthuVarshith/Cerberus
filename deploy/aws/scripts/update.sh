#!/usr/bin/env bash
# Pull the latest code on the instance and restart the App, via SSM Run Command (no SSH).
#
#   ./update.sh <instance-id> [git-ref]
set -euo pipefail

REGION="${AWS_REGION:-ap-south-1}"
INSTANCE="${1:?usage: update.sh <instance-id> [git-ref]}"
REF="${2:-upgrade/final}"
# The ref is interpolated into a remote shell command: allow only plain branch/tag/SHA characters.
if ! [[ "$REF" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]]; then
  echo "update.sh: refusing unusual git ref: $REF" >&2
  exit 2
fi

aws ssm send-command --region "$REGION" --instance-ids "$INSTANCE" \
  --document-name AWS-RunShellScript \
  --comment "Cerberus update to $REF" \
  --parameters commands="[
    \"cd /opt/cerberus/src\",
    \"sudo -u cerberus git fetch --depth 1 origin '$REF'\",
    \"sudo -u cerberus git checkout -q FETCH_HEAD\",
    \"sudo -u cerberus /opt/cerberus/venv/bin/pip install -q -r autonomous-pr-fixer/requirements.txt\",
    \"docker build -q -t cerberus-sandbox:py3.11 autonomous-pr-fixer/sandbox\",
    \"systemctl restart cerberus-app\",
    \"systemctl --no-pager status cerberus-app | head -5\"
  ]" \
  --query Command.CommandId --output text
