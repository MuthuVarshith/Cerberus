"""Rust projects."""
from __future__ import annotations

from harness.languages.source_pack import SourcePack


class RustPack(SourcePack):
    name = "rust"
    label = "Rust"
    extensions = (".rs",)
    image = "cerberus-sandbox:rust1"
    dockerfile = "rust.Dockerfile"
    fence = "rust"
    manifests = ("Cargo.toml",)
    build_files = ("Cargo.toml", "Cargo.lock", "rust-toolchain", "rust-toolchain.toml", "build.rs")
    snippets = {"rust": "reproduce.rs", "rs": "reproduce.rs"}
    snippet_help = "For a Rust project"
    example_source = "src/parser.rs"
    example_test = "tests/parser.rs"
    scratch_suffixes = (".rs",)

    @staticmethod
    def is_test_path(path: str) -> bool:
        return False
