"""What a source file defines and imports, and the reading of source files. The same for every language with a parser."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Iterator, List, Optional, Set, Tuple

SKIP_DIRS = frozenset({"node_modules", "dist", "build", "coverage", "out", "vendor", "bower_components", "__pycache__", "venv", "env"})
MAX_FILE_BYTES = 1024 * 1024


@dataclass
class Definition:
    name: str
    kind: str  # function, class, method, type or value
    start: int
    end: int
    parent: Optional[str] = None
    parameters: List[str] = field(default_factory=list)

    @property
    def qualified_name(self) -> str:
        return f"{self.parent}.{self.name}" if self.parent else self.name


@dataclass
class Import:
    source: str
    line: int
    names: List[str] = field(default_factory=list)  # local names it binds


@dataclass
class Source:
    definitions: List[Definition] = field(default_factory=list)
    imports: List[Import] = field(default_factory=list)
    identifiers: Set[str] = field(default_factory=set)
    called: Set[str] = field(default_factory=set)  # names called or constructed, or the object a method is called on
    test_names: List[str] = field(default_factory=list)
    clean: bool = True  # False: the parser met something it does not understand


@lru_cache(maxsize=None)
def tree_sitter_parser(module: str, function: str = "language") -> Any:
    """Parser of an installed grammar package, such as tree_sitter_go."""
    import importlib

    from tree_sitter import Language, Parser
    return Parser(Language(getattr(importlib.import_module(module), function)()))


def node_text(node: Any) -> str:
    return node.text.decode("utf-8", "replace") if node is not None else ""


def read_text(workspace_dir: str, rel_path: str) -> Optional[str]:
    """A regular workspace file as text; None for links, directories, and files too large to be written by hand."""
    full = os.path.join(workspace_dir, *rel_path.split("/"))
    try:
        if os.path.islink(full) or not os.path.isfile(full) or os.path.getsize(full) > MAX_FILE_BYTES:
            return None
        with open(full, "r", encoding="utf-8-sig", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def walk_files(workspace_dir: str, extensions: Tuple[str, ...], skip_dirs: frozenset = SKIP_DIRS) -> Iterator[str]:
    """Files with these endings, in a fixed order, outside skipped and hidden directories. Links are not followed."""
    for root, dirs, files in os.walk(workspace_dir):
        dirs[:] = [d for d in sorted(dirs) if d not in skip_dirs and not d.startswith(".")]
        for name in sorted(files):
            full = os.path.join(root, name)
            if name.endswith(extensions) and not os.path.islink(full):
                yield os.path.relpath(full, workspace_dir).replace(os.sep, "/")
