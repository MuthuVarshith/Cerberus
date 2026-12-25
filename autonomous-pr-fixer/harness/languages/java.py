"""Java projects."""
from __future__ import annotations

from harness.languages.source_pack import SourcePack


class JavaPack(SourcePack):
    name = "java"
    label = "Java"
    extensions = (".java",)
    image = "cerberus-sandbox:java21"
    dockerfile = "java.Dockerfile"
    fence = "java"
    manifests = ("pom.xml", "build.gradle", "build.gradle.kts")
    build_files = ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "gradle.properties")
    snippets = {"java": "ReproduceTest.java"}
    snippet_help = "For a Java project"
    example_source = "src/main/java/org/example/Parser.java"
    example_test = "src/test/java/org/example/ParserTest.java"
    scratch_suffixes = (".java",)

    @staticmethod
    def is_test_path(path: str) -> bool:
        return False
