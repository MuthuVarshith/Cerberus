"""Does reading a language need a parser? Definitions found by Tree-sitter and by the best single-line regular expression.

    python evaluation/language_definitions.py --language javascript --output results/javascript/definitions.json CLONE [CLONE ...]

The gate needs the function or class around a changed line, so what counts is methods and functions with their extent.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from harness.languages import PACKS
from harness.languages.source import read_text

NAME = r"([A-Za-z_$][\w$]*)"
JAVASCRIPT = re.compile(
    rf"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\s*\*?\s*{NAME}|(?:abstract\s+)?class\s+{NAME}"
    rf"|(?:const|let|var)\s+{NAME}\s*(?::[^=]+)?=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*(?::[^=]+)?=>|{NAME}\s*=>)"
    rf"|(?:(?:public|private|protected|static|readonly|async|get|set)\s+)*\*?{NAME}\s*\([^)]*\)\s*(?::[^{{]+)?\{{\s*$)")
_MODIFIERS = r"(?:(?:public|private|protected|internal|static|final|abstract|sealed|virtual|override|async|partial|readonly|synchronized|default)\s+)*"
_MEMBER = rf"^\s*(?:{_MODIFIERS}(?:class|interface|enum|record|struct)\s+{NAME}|{_MODIFIERS}[\w<>\[\],.? ]+\s{NAME}\s*\([^;]*$)"
#: The best single line for a definition in each language.
LINES = {
    "javascript": JAVASCRIPT,
    "java": re.compile(_MEMBER),
    "csharp": re.compile(_MEMBER),
    "go": re.compile(rf"^(?:func\s+(?:\([^)]*\)\s*)?{NAME}|type\s+{NAME})"),
    "php": re.compile(rf"^\s*(?:{_MODIFIERS}function\s+&?{NAME}|{_MODIFIERS}(?:class|interface|trait|enum)\s+{NAME})"),
    "rust": re.compile(rf"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:(?:const|async|unsafe|extern\s+\"C\")\s+)*(?:fn|struct|enum|trait|type)\s+{NAME}"),
}
KEYWORDS = frozenset({"if", "for", "while", "switch", "catch", "function", "return", "with", "new", "else", "foreach", "lock", "using", "match"})
KINDS = ("function", "class", "method")
TYPES = KINDS + ("type",)  # JavaScript was measured without its types


def measure(clone: str, language: str) -> dict:
    pack, pattern, kinds = PACKS[language], LINES[language], KINDS if language == "javascript" else TYPES
    parsed, matched, both, files = 0, 0, 0, 0
    for path in pack.source_files(clone):
        text = read_text(clone, path)
        if text is None or pack.is_test_path(path):
            continue
        files += 1
        tree = {(d.start, d.name) for d in pack.read_source(path, text).definitions if d.kind in kinds}
        lines = set()
        for number, line in enumerate(text.splitlines(), 1):
            m = pattern.match(line)
            name = next((g for g in m.groups() if g), "") if m else ""
            if name and name not in KEYWORDS:
                lines.add((number, name))
        parsed, matched, both = parsed + len(tree), matched + len(lines), both + len(tree & lines)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=clone, capture_output=True, text=True).stdout.strip()
    return {"project": os.path.basename(os.path.normpath(clone)), "commit": commit, "source_files": files,
            "tree_sitter": parsed, "regex": matched, "same": both}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("clones", nargs="+")
    parser.add_argument("--language", required=True, choices=sorted(LINES))
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    rows = [measure(c, args.language) for c in args.clones]
    total = {k: sum(r[k] for r in rows) for k in ("source_files", "tree_sitter", "regex", "same")}
    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump({"projects": rows, "total": total}, f, indent=2)
        f.write("\n")
    print(json.dumps(total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
