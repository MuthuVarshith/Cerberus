"""Go projects."""
from __future__ import annotations

from harness.languages.source_pack import SourcePack


class GoPack(SourcePack):
    name = "go"
    label = "Go"
    extensions = (".go",)
    image = "cerberus-sandbox:go1"
    dockerfile = "go.Dockerfile"
    fence = "go"
    manifests = ("go.mod",)
    build_files = ("go.mod", "go.sum", "go.work", "go.work.sum")
    snippets = {"go": "reproduce_test.go", "golang": "reproduce_test.go"}
    snippet_help = "For a Go project"
    example_source = "internal/parser/parser.go"
    example_test = "internal/parser/parser_test.go"
    scratch_suffixes = (".go",)

    @staticmethod
    def is_test_path(path: str) -> bool:
        return False
