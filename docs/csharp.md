# C#

The gate, the command line, the repair agent and the GitHub App work on C# projects whose tests run on Linux with
`dotnet`: libraries, console programs and ASP.NET Core back ends. The rules are the same as for Python: the reproduction
test must fail before the patch and pass after it, the rest of the suite must keep passing, and the patch must stay in
scope.

## Use it

```bash
docker build -t cerberus-sandbox:py3.11 sandbox/
docker build -t cerberus-sandbox:dotnet10 -f sandbox/dotnet.Dockerfile sandbox/
python main.py --repo ../shop --title "..." --body "..." --repro-test BugTests.cs --patch fix.diff
python main.py agent run --repo ../shop --issue "..." --repro-test BugTests.cs
```

- **Language.** The extension of the reproduction test decides. Without one, a solution or project file in the root or
  one directory down means C#. `language:` in `.cerberus.yml` overrides it.
- **Tests.** Every SDK-style test project outside `samples`, `templates` and `benchmarks` is tested, whether it uses xUnit,
  NUnit or MSTest. `test.command` in `.cerberus.yml` narrows it, for example `dotnet test tests/Shop.Tests -f net8.0`; the
  options understood are `-f`, `-c`, `--filter`, `--settings` and `-p:`.
- **Target framework.** Of several, the newest that the image can run is used. The image has the .NET 10 SDK and the
  runtimes of .NET 8, 9 and 10.
- **Install.** `dotnet restore` and a first build, with the network on. Later builds have no network. A test project that
  does not build before the patch is left out of both runs; if none builds, the run is refused.
- **Where the test goes.** A project compiles every `.cs` file below it, so the test becomes `CerberusReproduceTests.cs` in
  the directory of a test project: the one that `--repro-path` or the test's own path names, else the one that uses the
  same test framework and namespaces. Git ignores it and it never becomes part of a patch.
- **In a GitHub issue,** use a ```` ```csharp ```` block with a whole test file: `using` lines and a class with a `[Fact]`,
  `[Test]` or `[TestMethod]` method.

## What is different from Python

- **The project's own test file can be the reproduction test,** as it is after a fix. The old file declares the same
  classes, and both cannot be compiled. While the reproduction runs, the old file is left out of the build by an MSBuild file
  in `.cerberus/`; no file of the repository changes. In the run of the whole suite the old file is back.
- A patch that does not compile has no test results, and is refused.
- Project facts (test projects, target framework, how tests start) are settled once, before the patch. Project files,
  `*.props`, `*.targets`, `global.json` and NuGet files are outside the default scope.
- A patch that adds code which runs around other tests (`[SetUpFixture]`, `[AssemblyInitialize]`, a module initializer or an
  `[assembly: ...]` attribute in a test project) is refused.
- "Method not found", a type or an assembly that cannot be loaded, a broken fixture and a timeout do not count as a
  reproduction of the bug.
- Analyzers, warnings as errors and the NuGet audit are off, because the reproduction test need not follow the project's
  style rules.

## Limits

- Linux only: WPF, Windows Forms, .NET Framework and Unity projects do not run. Neither do F# and Visual Basic tests.
- A `global.json` that asks for an SDK the image does not have stops the setup.
- Every test in the reproduction file must pass after the fix, so a file with a skipped test in it is refused. The rule is
  the same for Python.
- Tests that need a database or the network fail. The sandbox has 2 GB of memory for the build and its tests.
- Video bugs, incidents, joint testing (`uses`), code retrieval, model-written reproduction tests (`--use-llm-repro`) and
  Jira issues still need Python tests.

## Measured

**Real fixes from project history** (`results/csharp/history.json`, made by `evaluation/language_history.py` with the code at
`ac5fea6`). The newest commits titled "fix" of CsvHelper, FluentValidation, Scriban and YamlDotNet, 12 in all. The gate got
the code before the fix, the project's own changed test file, and the real fix:

| Outcome | Fixes |
|---|---|
| Admitted | 6 |
| Refused, though the fix is good | 5 |
| Could not be installed (its `global.json` asks for an SDK the image does not have) | 1 |

So 6 of the 11 usable fixes were admitted (55%, 95% interval 28% to 79%). The five refusals of good fixes:

- 2: the test does not use a name from the commit title that is also a name in the code.
- 1: the test reaches the project's code only through another test file.
- 1: the test uses a class that the fix adds, so it does not compile before the fix. No test result means no evidence.
- 1: a mistake in Cerberus. One of the project's own tests started a restore without the network, and the package audit that
  failed there stopped the next build. The audit is now off for such builds too, and a rerun of this fix was admitted
  (`results/csharp/history-rerun.json`). The other eleven were not run again, so the count above stays as it was.

**Reading source files** (`results/csharp/definitions.json`): in 4 projects the parser found 8,827 types and methods. A regular
expression found 5,889, of which 4,978 start on the line the parser gives. An attribute on the line above counts as a
difference, so this is no error rate.

**Not measured:** how often a model fixes C# bugs, and how many wrong patches the gate lets through. The kinds of patch in
`tests/test_csharp_docker.py` are a check that it works, not a rate.
