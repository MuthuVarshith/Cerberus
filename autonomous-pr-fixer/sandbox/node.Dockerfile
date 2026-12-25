# Cerberus sandbox image for JavaScript and TypeScript projects: the Python image plus Node.js.
# Python stays because PID 1 of every container is a small Python program.
# Build from autonomous-pr-fixer/, after the Python image:
#   docker build -t cerberus-sandbox:node22 -f sandbox/node.Dockerfile sandbox/
ARG BASE=cerberus-sandbox:py3.11
FROM node:22-slim AS node

FROM ${BASE}
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && ln -s ../lib/node_modules/corepack/dist/corepack.js /usr/local/bin/corepack

# Outside /tmp, which is a small in-memory disk in the sandbox, and outside the workspace.
ENV npm_config_cache=/opt/cache/npm \
    npm_config_store_dir=/opt/cache/pnpm \
    YARN_CACHE_FOLDER=/opt/cache/yarn \
    COREPACK_HOME=/opt/cache/corepack \
    COREPACK_ENABLE_DOWNLOAD_PROMPT=0 \
    npm_config_update_notifier=false \
    npm_config_manage_package_manager_versions=false \
    HUSKY=0
RUN npm install -g --no-audit --no-fund pnpm@10 yarn@1.22.22 && rm -rf /opt/cache && mkdir -p /opt/cache
