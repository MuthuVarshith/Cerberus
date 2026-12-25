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

