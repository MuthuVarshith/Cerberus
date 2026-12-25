# Cerberus sandbox image for front-end tests that need a real browser: the Node.js image plus Chromium.
# Build from autonomous-pr-fixer/, after the Node.js image:
#   docker build -t cerberus-sandbox:node22-browser -f sandbox/browser.Dockerfile sandbox/
ARG BASE=cerberus-sandbox:node22
FROM ${BASE}
RUN apt-get update && apt-get install -y --no-install-recommends chromium fonts-liberation && rm -rf /var/lib/apt/lists/*
# The container is the sandbox: it has no network, no capabilities and no host files, and Chromium's own
# sandbox needs privileges it does not get. /dev/shm is too small for a browser there.
RUN printf '#!/bin/sh\nexec /usr/bin/chromium --no-sandbox --disable-dev-shm-usage --disable-gpu "$@"\n' > /usr/local/bin/cerberus-chromium \
    && chmod +x /usr/local/bin/cerberus-chromium
ENV CHROME_BIN=/usr/local/bin/cerberus-chromium
