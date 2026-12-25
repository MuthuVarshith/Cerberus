"""One small C# solution, tested with xUnit, NUnit or MSTest."""
from __future__ import annotations

from tests.language_checks import Project

BUGGY = "                result[^1] = new Interval(last.Start, item.End);\n"
FIXED = "                result[^1] = new Interval(last.Start, Math.Max(last.End, item.End));\n"
WRONG = "                result[^1] = new Interval(last.Start, item.Start);\n"
BREAKS = "                result[^1] = new Interval(last.Start, 10);\n"

SOURCE = f"""using System;
using System.Collections.Generic;
using System.Linq;

namespace Shop.Text;

public record Interval(int Start, int End);

public static class Intervals
{{
    public static List<Interval> Merge(IEnumerable<Interval> items)
    {{
        var result = new List<Interval>();
        foreach (var item in items.OrderBy(i => i.Start))
        {{
            if (result.Count > 0 && item.Start <= result[^1].End)
            {{
                var last = result[^1];
{BUGGY}            }}
            else
            {{
                result.Add(item);
            }}
        }}
        return result;
    }}
}}
"""

_LIBRARY = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
  </PropertyGroup>
</Project>
"""

#: framework -> packages, using line, class attribute, test attribute, equality assertion
_FRAMEWORKS = {
    "xunit": ('<PackageReference Include="xunit" Version="2.9.3" />\n    <PackageReference Include="xunit.runner.visualstudio" Version="3.1.4" />',
              "using Xunit;", "", "[Fact]", "Assert.Equal"),
    "nunit": ('<PackageReference Include="NUnit" Version="4.3.2" />\n    <PackageReference Include="NUnit3TestAdapter" Version="5.0.0" />',
              "using NUnit.Framework;", "[TestFixture]\n", "[Test]", "ClassicAssert.AreEqual"),
    "mstest": ('<PackageReference Include="MSTest.TestFramework" Version="3.8.3" />\n    <PackageReference Include="MSTest.TestAdapter" Version="3.8.3" />',
               "using Microsoft.VisualStudio.TestTools.UnitTesting;", "[TestClass]\n", "[TestMethod]", "Assert.AreEqual"),
}


def project(framework: str = "xunit", reproduction_name: str = "ReproduceTests.cs") -> Project:
    packages, using, on_class, on_test, equal = _FRAMEWORKS[framework]
    using += "\nusing NUnit.Framework.Legacy;" if framework == "nunit" else ""

    def tests(name: str, body: str) -> str:
        return (f"using System.Linq;\nusing Shop.Text;\n{using}\n\nnamespace Shop.Text.Tests;\n\n{on_class}public class {name}\n{{\n{body}}}\n")

    def case(name: str, given: str, expected: str) -> str:
        return (f"    {on_test}\n    public void {name}()\n    {{\n        var merged = Intervals.Merge(new[] {{ {given} }});\n"
                f"        {equal}(\"{expected}\", string.Join(\" \", merged.Select(i => $\"{{i.Start}}-{{i.End}}\")));\n    }}\n")

    existing = tests("IntervalsTests", case("KeepsSeparateIntervals", "new Interval(5, 6), new Interval(1, 2)", "1-2 5-6")
                     + case("JoinsOverlappingIntervals", "new Interval(1, 3), new Interval(2, 5)", "1-5"))
    reproduction = tests("NestedIntervalTests", case("KeepsTheLongerEnd", "new Interval(1, 10), new Interval(2, 3)", "1-10"))
    return Project(
        title="Merge loses the end of a long interval", body="`Intervals.Merge` of 1-10 and 2-3 returns 1-3 instead of 1-10.",
        files={
            "Shop.slnx": '<Solution>\n  <Project Path="src/Shop.Text/Shop.Text.csproj" />\n  <Project Path="tests/Shop.Text.Tests/Shop.Text.Tests.csproj" />\n</Solution>\n',
            ".gitignore": "bin/\nobj/\n",
            "src/Shop.Text/Shop.Text.csproj": _LIBRARY,
            "src/Shop.Text/Intervals.cs": SOURCE,
            "tests/Shop.Text.Tests/Shop.Text.Tests.csproj": f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
    <IsPackable>false</IsPackable>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.14.1" />
    {packages}
    <ProjectReference Include="../../src/Shop.Text/Shop.Text.csproj" />
  </ItemGroup>
</Project>
""",
            "tests/Shop.Text.Tests/IntervalsTests.cs": existing,
        },
        source="src/Shop.Text/Intervals.cs", test_path="tests/Shop.Text.Tests/IntervalsTests.cs",
        reproduction=reproduction, reproduction_name=reproduction_name, symbol="Merge",
        buggy=BUGGY, fixed=FIXED, wrong=WRONG, breaks=BREAKS,
        extra_files={"src/Shop.Text/Extra.cs": "namespace Shop.Text;\n\npublic static class Extra\n{\n    public const int Value = 1;\n}\n"})


def with_new_test(framework: str = "xunit") -> Project:
    """The reproduction test is the project's own test file as it is after the fix: the old file has the same class."""
    found = project(framework, "tests/Shop.Text.Tests/IntervalsTests.cs")
    extra = found.reproduction[found.reproduction.index("{\n") + 2:]
    found.reproduction = found.files[found.test_path].rstrip()[:-1] + extra
    return found
