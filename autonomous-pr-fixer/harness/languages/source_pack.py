"""The part of a language pack that is the same for every language read with a parser.

A language adds: how to parse a file (`read_source`), what its tests are called (`is_test_path`, `is_test_setup`), which
files an import means (`resolve`), and how the project is installed and tested. Its reproduction test sits among the
project's own tests, named with REPRO_WORDS and hidden from git, because the project's runner has to find it there.

A pack is made once per workspace, from the base commit, so a patch cannot change how it is judged.
"""
from __future__ import annotations

import fnmatch
import os
import posixpath
import re
import shlex
from typing import Any, Dict, Iterable, Iterator, List, Optional, Pattern, Set, Tuple

from harness.languages.base import LanguagePack, code_identifiers
from harness.languages.source import SKIP_DIRS, Source, read_text, walk_files

CONTAINER_WORKDIR = "/workspace"
#: In the file name of every reproduction test Cerberus places, in the spelling the language needs.
REPRO_WORDS = ("cerberus", "reproduce")


def is_reproduction_file(path: str) -> bool:
    return "".join(REPRO_WORDS) in re.sub(r"[-_]", "", path).lower()


class SourcePack(LanguagePack):
    #: File name patterns in the root that say a project of this language is there.
    manifests: Tuple[str, ...] = ()
    #: File name patterns of dependency and build files. A patch may change them only when the scope names them.
    build_files: Tuple[str, ...] = ()
    #: Directories with dependencies or build output.
    skip_dirs: frozenset = SKIP_DIRS
    #: Those of `extensions` that hold no code: not counted when guessing a project's language, and no test names them.
    markup: Tuple[str, ...] = ()
    #: Markdown code block languages, and the file name a reproduction test from such a block starts with.
    snippets: Dict[str, str] = {}
    #: Matches a code block that contains a test.
    snippet_test: Pattern[str] = re.compile(r"(?!)")
    #: How to write that block, for the help comment on an issue.
    snippet_help: str = ""
    #: Shown to the agent in tool descriptions.
    example_source: str = ""
    example_test: str = ""
    #: Endings of the debug files an agent leaves behind.
    scratch_suffixes: Tuple[str, ...] = ()

    def __init__(self, workspace_dir: str, test_command: Optional[str] = None):
        self.workspace_dir = workspace_dir
        self.test_command = test_command

    # What a language answers from a path or a text alone

    @staticmethod
    def is_test_path(path: str) -> bool:
        """Whether a file of this language is part of the tests. It sees the files of every project, so it must
        look at the ending first."""
        raise NotImplementedError

    @staticmethod
    def is_test_setup(path: str) -> bool:
        """Files that change how other tests run, as conftest.py does for pytest. They count as tests too."""
        return False

    @staticmethod
    def is_generated(path: str) -> bool:
        return False

    @staticmethod
    def read_source(path: str, text: str) -> Source:
        raise NotImplementedError

    @staticmethod
    def module_name(path: str) -> str:
        """What people call a file."""
        return path.rsplit("/", 1)[-1].split(".")[0]

    @classmethod
    def source_files(cls, workspace_dir: str) -> Iterator[str]:
        """Source files a person writes, in a fixed order."""
        return (path for path in walk_files(workspace_dir, cls.extensions, cls.skip_dirs) if not cls.is_generated(path))

    @classmethod
    def is_project(cls, workspace_dir: str) -> bool:
        return any(fnmatch.fnmatchcase(name, pattern) for name in os.listdir(workspace_dir) for pattern in cls.manifests)

    @classmethod
    def is_build_file(cls, path: str) -> bool:
        return any(fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pattern) for pattern in cls.build_files)

    def resolve(self, source: str, importer: str) -> List[str]:
        """The repository files an import in `importer` means; none for a dependency."""
        raise NotImplementedError

    # The reproduction test

    def syntax_error(self, test_code: str, test_path: str) -> Optional[str]:
        return None  # the compiler or runner says so: Tree-sitter can lag behind new syntax

    def repository_symbols(self, workspace_dir: str) -> Set[str]:
        names: Set[str] = set()
        for path in self.source_files(workspace_dir):
            if self.is_test_path(path) or path.endswith(self.markup):
                continue
            names.add(self.module_name(path))
            names.update(d.name for d in self.read_source(path, read_text(workspace_dir, path) or "").definitions
                         if d.parent is None or d.kind == "method")
        return names

    def check_test_relevance(self, test_code: str, workspace_dir: str, issue_text: str,
                             repo_symbols: Optional[Set[str]], test_path: str) -> Optional[str]:
        source = self.read_source(test_path, test_code)
        symbols = repo_symbols if repo_symbols is not None else self.repository_symbols(workspace_dir)
        for path in self.referenced_files(issue_text, workspace_dir):
            issue_text = issue_text.replace(path, " ")  # a file the issue points to is no name the test has to use
        named = code_identifiers(issue_text) & symbols
        if named and not source.identifiers & named:
            return f"the test does not reference any repository symbol named in the issue ({', '.join(sorted(named))})"
        own = {d.name for d in source.definitions}
        return None if (source.identifiers - own) & symbols else "the test does not use any code from the repository"

    def location_kind(self, location: Optional[str], workspace_dir: str, test_path: str) -> str:
        if not location:
            return "unknown"
        path = location.replace("\\", "/")
        for root in (CONTAINER_WORKDIR, workspace_dir.replace("\\", "/")):
            path = path[len(root) + 1:] if path.startswith(f"{root}/") else path
        path = posixpath.normpath(path)
        if path == test_path:
            return "test"
        if posixpath.isabs(path) or path.startswith("..") or self.skip_dirs & set(path.split("/")[:-1]):
            return "external"
        return "repo" if os.path.isfile(os.path.join(workspace_dir, path)) else "external"

    # Source code

    def looks_like_test(self, path: str) -> bool:
        return self.is_test_path(path)

    def test_names(self, path: str, source: str) -> List[str]:
        return self.read_source(path, source).test_names

    def module_files(self, name: str, paths: Iterable[str]) -> List[str]:
        want = re.sub(r"\.\w+$", "", name) if name.endswith(self.extensions) else name
        return [p for p in paths if f"/{p.rsplit('.', 1)[0]}".endswith(f"/{want}")]

    def referenced_files(self, text: str, workspace_dir: str) -> List[str]:
        """Paths as the issue or a stack trace writes them."""
        endings = "|".join(re.escape(e) for e in sorted(self.extensions, key=len, reverse=True))
        found: List[str] = []
        for match in re.finditer(rf"(?:{CONTAINER_WORKDIR}/)?((?:[\w@.-]+/)*[\w@.-]+(?:{endings}))\b", text):
            path = re.sub(r"^(\.{1,2}/)+", "", match.group(1))
            if path not in found and not self.skip_dirs & set(path.split("/")[:-1]):
                found.append(path)
        return found

    def changed_symbols(self, sandbox: Any, ranges: Dict[str, Dict[str, List[Tuple[int, int]]]]) -> Dict[str, Dict[str, object]]:
        base = getattr(sandbox, "base_commit", None) or "HEAD"
        result: Dict[str, Dict[str, object]] = {}
        for path, sides in ranges.items():
            texts = []
            if sides.get("old"):
                blob = sandbox.exec(f"git cat-file blob {shlex.quote(f'{base}:{path}')}")
                texts.append((blob.stdout if blob.exit_code == 0 else None, sides["old"]))
            if sides.get("new"):
                texts.append((read_text(sandbox.workspace_dir, path), sides["new"]))
            symbols: Set[str] = set()
            for text, changed in texts:
                definitions = self.read_source(path, text).definitions if text is not None else []
                for line in (n for first, last in changed for n in range(first, last + 1)):
                    around = [d for d in definitions if d.start <= line <= d.end]
                    symbols.add(min(around, key=lambda d: d.end - d.start).qualified_name if around else "<module>")
            result[path] = {"symbols": sorted(symbols), "parsed": all(t is not None for t, _ in texts)}
        return result
