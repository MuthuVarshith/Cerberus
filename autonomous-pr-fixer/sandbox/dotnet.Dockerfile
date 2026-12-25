# Cerberus sandbox image for C# projects: the Python image plus the .NET SDK.
# Python stays because PID 1 of every container is a small Python program, and the test results are merged by another.
# Build from autonomous-pr-fixer/, after the Python image:
#   docker build -t cerberus-sandbox:dotnet10 -f sandbox/dotnet.Dockerfile sandbox/
ARG BASE=cerberus-sandbox:py3.11
FROM mcr.microsoft.com/dotnet/sdk:10.0 AS sdk
FROM mcr.microsoft.com/dotnet/aspnet:9.0 AS net9
FROM mcr.microsoft.com/dotnet/aspnet:8.0 AS net8

FROM ${BASE}
# ICU for cultures: without it .NET compares and formats text differently than on a developer's machine.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata $(apt-cache search --names-only '^libicu[0-9]+$' | cut -d' ' -f1) \
    && rm -rf /var/lib/apt/lists/*
COPY --from=sdk /usr/share/dotnet /usr/share/dotnet
# Tests that target .NET 8 or 9 run on their own runtime; the SDK builds for all of them.
COPY --from=net9 /usr/share/dotnet/shared /usr/share/dotnet/shared
COPY --from=net8 /usr/share/dotnet/shared /usr/share/dotnet/shared
RUN ln -s /usr/share/dotnet/dotnet /usr/local/bin/dotnet

# Caches are outside /tmp, which is a small in-memory disk in the sandbox, and outside the workspace.
# The sandbox has 256 threads and 2 GB of memory, so no build server or idle MSBuild process may stay behind.
ENV NUGET_PACKAGES=/opt/cache/nuget/packages \
    NUGET_HTTP_CACHE_PATH=/opt/cache/nuget/http \
    NUGET_SCRATCH=/opt/cache/nuget/scratch \
    DOTNET_CLI_HOME=/opt/cache/dotnet \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_NOLOGO=1 \
    DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1 \
    DOTNET_GENERATE_ASPNET_CERTIFICATE=false \
    DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE=1 \
    DOTNET_CLI_USE_MSBUILD_SERVER=0 \
    MSBUILDDISABLENODEREUSE=1 \
    UseSharedCompilation=false \
    DOTNET_ROLL_FORWARD=Major \
    DOTNET_gcServer=0 \
    TESTINGPLATFORM_TELEMETRY_OPTOUT=1
RUN mkdir -p /opt/cache/nuget/packages /opt/cache/nuget/http /opt/cache/nuget/scratch /opt/cache/dotnet && dotnet --version
