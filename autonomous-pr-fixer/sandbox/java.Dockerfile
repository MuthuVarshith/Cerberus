# Cerberus sandbox image for Java projects: the Python image plus JDK 21, Maven and Gradle.
# Python stays because PID 1 of every container is a small Python program.
# Build from autonomous-pr-fixer/, after the Python image:
#   docker build -t cerberus-sandbox:java21 -f sandbox/java.Dockerfile sandbox/
ARG BASE=cerberus-sandbox:py3.11
FROM maven:3.9-eclipse-temurin-21 AS maven
FROM gradle:8.14-jdk21-alpine AS gradle

FROM ${BASE}
COPY --from=maven /opt/java/openjdk /opt/java/openjdk
COPY --from=maven /usr/share/maven /usr/share/maven
COPY --from=gradle /opt/gradle /opt/gradle
RUN ln -s /usr/share/maven/bin/mvn /usr/local/bin/mvn && ln -s /opt/gradle/bin/gradle /usr/local/bin/gradle

# Outside /tmp, which is a small in-memory disk without native libraries in the sandbox, and outside the workspace.
ENV JAVA_HOME=/opt/java/openjdk \
    PATH=/opt/java/openjdk/bin:$PATH \
    MAVEN_ARGS=-Dmaven.repo.local=/opt/cache/maven \
    MAVEN_OPTS=-Djansi.tmpdir=/opt/cache \
    GRADLE_USER_HOME=/opt/cache/gradle
RUN mkdir -p /opt/cache
