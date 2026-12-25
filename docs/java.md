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

- JDK 21 unless the image is built for another one. For Java 25 add `--build-arg JDK=25 --build-arg GRADLE=9` and name the
  image in `CERBERUS_SANDBOX_IMAGE_JAVA`. Five of the tests in `tests/test_java_docker.py`, with
  Maven and Gradle, passed on such an image. It is not the default, because Java 25 needs
  [Gradle 9.1 or newer](https://docs.gradle.org/current/userguide/compatibility.html). A project that asks for a JDK the
  image does not have, or compiles for Java 7 or older, does not build. Kotlin, Scala and
  Groovy tests, Android, Ant and Bazel are not supported.
- Integration tests run only if the configured command runs them. Tests that need a database or the network fail.
- Each run compiles from scratch, so a large project is slow. The sandbox has 2 GB of memory for the build and its tests.
- Every test in the reproduction class must pass after the fix, so a class with a skipped test in it is refused. The rule
  is the same for Python.
- Video bugs, incidents, joint testing (`uses`), code retrieval, model-written reproduction tests (`--use-llm-repro`) and
  Jira issues still need Python tests.

## Measured

**Real fixes from project history** (`results/java/history.json`, made by `evaluation/language_history.py` with the code at
`c23cda0`). The newest commits titled "fix" of Commons CLI, Commons Codec, Gson and jsoup, 10 in all. The gate got the
code before the fix, the project's own changed test file, and the real fix:

| Outcome | Fixes |
|---|---|
| Admitted | 3 |
| Refused, though the fix is good | 3 |
| Refused rightly: the test passes without the fix | 1 |
| Could not be installed (Gson: one of its modules needs the packaged jar, which `mvn test` does not build) | 3 |

So 3 of the 6 usable fixes were admitted (50%, 95% interval 19% to 81%). Six fixes are too few for more than a first
impression. The three refusals of good fixes:

- 1: the test calls a method that the fix adds, so it does not compile before the fix. No test result means no evidence.
- 1: the test class has two tests that are switched off with `@Disabled`. The other 89 passed after the fix. Passing only the tests that show the bug avoids it.
- 1: the test does not use a name from the commit title that is also a name in the code ("forms").

**Reading source files** (`results/java/definitions.json`): in 5 projects the parser found 6,287 types and
methods. A regular expression found 6,199, of which 4,267 start on the line the parser gives. An annotation on the line
above counts as a difference, so this is no error rate. The parser is needed because the gate must know where each ends.

**Not measured:** how often a model fixes Java bugs, and how many wrong patches the gate lets through. The kinds of patch in
`tests/test_java_docker.py` are a check that it works, not a rate.

