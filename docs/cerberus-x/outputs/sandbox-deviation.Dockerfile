# Deviation from autonomous-pr-fixer/sandbox/Dockerfile (commit 053e381), for this cloud
# container only: deb.debian.org is blocked by the egress policy (HTTP 403), so instead of
# python:3.11-slim + apt-get install git coreutils, use the official python:3.11 image,
# which already contains git and coreutils. Everything else is identical.
FROM python:3.11
COPY ccr-ca.crt /tmp/ccr-ca.crt
# Proxy CA used for this pip step only (TLS is re-terminated by the egress proxy), then deleted.
RUN PIP_CERT=/tmp/ccr-ca.crt pip install --no-cache-dir "pytest>=8,<9" && rm /tmp/ccr-ca.crt
RUN git config --system --add safe.directory '*' \
    && git config --system user.name "Cerberus" \
    && git config --system user.email "cerberus@localhost" \
    && git config --system core.autocrlf false
WORKDIR /workspace
