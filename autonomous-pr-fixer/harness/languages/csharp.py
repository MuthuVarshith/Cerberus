"""C# projects."""
from __future__ import annotations

from harness.languages.source_pack import SourcePack


class CSharpPack(SourcePack):
    name = "csharp"
    label = "C#"
    extensions = (".cs",)
    image = "cerberus-sandbox:dotnet10"
    dockerfile = "dotnet.Dockerfile"
    fence = "csharp"
    manifests = ("*.sln", "*.slnx", "*.csproj")
    build_files = ("*.sln", "*.slnx", "*.csproj", "*.props", "*.targets", "packages.lock.json", "global.json", "nuget.config", "NuGet.config")
    snippets = {"csharp": "ReproduceTests.cs", "cs": "ReproduceTests.cs", "c#": "ReproduceTests.cs"}
    snippet_help = "For a C# project"
    example_source = "src/Example/Parser.cs"
    example_test = "tests/Example.Tests/ParserTests.cs"
    scratch_suffixes = (".cs",)

    @staticmethod
    def is_test_path(path: str) -> bool:
        return False
