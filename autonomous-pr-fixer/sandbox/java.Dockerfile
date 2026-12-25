# Cerberus sandbox image for Java projects: the Python image plus a JDK, Maven and Gradle.
# Python stays because PID 1 of every container is a small Python program.
# Build from autonomous-pr-fixer/, after the Python image:
#   docker build -t cerberus-sandbox:java21 -f sandbox/java.Dockerfile sandbox/
# Java 21 is the default because Java 25 needs Gradle 9.1 or newer, and a project's own wrapper is often older. For Java 25:
#   docker build -t cerberus-sandbox:java25 --build-arg JDK=25 --build-arg GRADLE=9 -f sandbox/java.Dockerfile sandbox/
ARG BASE=cerberus-sandbox:py3.11
ARG JDK=21
ARG GRADLE=8.14
FROM maven:3.9-eclipse-temurin-${JDK} AS maven
FROM gradle:${GRADLE}-jdk${JDK}-alpine AS gradle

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
