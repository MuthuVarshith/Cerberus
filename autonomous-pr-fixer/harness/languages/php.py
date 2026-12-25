"""PHP projects."""
from __future__ import annotations

from harness.languages.source_pack import SourcePack


class PhpPack(SourcePack):
    name = "php"
    label = "PHP"
    extensions = (".php",)
    image = "cerberus-sandbox:php8"
    dockerfile = "php.Dockerfile"
    fence = "php"
    manifests = ("composer.json",)
    build_files = ("composer.json", "composer.lock")
    snippets = {"php": "ReproduceTest.php"}
    snippet_help = "For a PHP project"
    example_source = "src/Parser.php"
    example_test = "tests/ParserTest.php"
    scratch_suffixes = (".php",)

    @staticmethod
    def is_test_path(path: str) -> bool:
        return False
