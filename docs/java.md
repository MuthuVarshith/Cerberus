# Java

The gate, the command line, the repair agent and the GitHub App work on Java projects that Maven or Gradle builds and
JUnit or TestNG tests. The rules are the same as for Python: the reproduction test must fail before the patch and pass
after it, the rest of the suite must keep passing, and the patch must stay in scope.

## Use it

```bash
docker build -t cerberus-sandbox:py3.11 sandbox/
docker build -t cerberus-sandbox:java21 -f sandbox/java.Dockerfile sandbox/
python main.py --repo ../shop --title "..." --body "..." --repro-test CartTest.java --patch fix.diff
python main.py agent run --repo ../shop --issue "..." --repro-test CartTest.java
```

- **Language.** The extension of the reproduction test decides. Without one, `pom.xml` or a Gradle build file in the
  repository's root means Java, unless most of its source files are in another language. `language:` in
  `.cerberus.yml` overrides both.
- **Build.** `mvn test` where there is a `pom.xml`, else `gradle test` with the project's own wrapper. `test.command` in
  `.cerberus.yml` can be one other `mvn` or `gradle` command, for example `mvn verify -Pfast` or `cd server && mvn test`.
- **Install.** Maven and Gradle download a dependency when it is first used, so setup builds the project and runs one
  small test class per module, with network access. Everything after that runs offline.
- **The test.** Pass a whole class with its `package` line. Cerberus puts it among the tests of that package as
  `CerberusReproduceTest.java`, where Git ignores it. The class keeps its name. It may be the new version of a test class
  the project already has.
- **In a GitHub issue,** use a ```` ```java ```` block with a whole test class.

## What is different from Python

- Every run builds a fresh copy of the workspace inside the container, without earlier classes and reports. A stale class
  or report cannot count as a result, and a build that is stopped leaves the workspace as it was.
- Code that does not compile leaves no report, which is never a pass. A build that fails, or a test process that crashes,
  counts as a failure even if every reported test passed.
- An exception counts as the bug only if it comes out of the project's own code (or the issue names it), and only inside a
  test method. A failing `@BeforeEach` or a missing class means the test is broken.
- Checkstyle, PMD, SpotBugs, licence and format checks are switched off in Maven builds: they judge style, and the
  reproduction test has no licence header.
- Project facts (build tool, its directory, source directories) are read once, before the patch. Build files are outside
  the default scope.

## Limits

- JDK 21 only. A project that asks for another JDK, or compiles for Java 7 or older, does not build. Kotlin, Scala and
  Groovy tests, Android, Ant and Bazel are not supported.
- Integration tests run only if the configured command runs them. Tests that need a database or the network fail.
- Each run compiles from scratch, so a large project is slow. The sandbox has 2 GB of memory for the build and its tests.
- Every test in the reproduction class must pass after the fix, so a class with a skipped test in it is refused. The rule
  is the same for Python.
- Video bugs, incidents, joint testing (`uses`), code retrieval, model-written reproduction tests (`--use-llm-repro`) and
  Jira issues still need Python tests.

@@MEASURED@@
