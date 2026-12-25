"""Locating an edit in a file when the model's text is right but its layout is not.

Nothing here guesses at content: a match needs every line equal, apart from one indentation
difference shared by the whole block, and it must be the only match in the file. The gate still
judges the resulting diff.
"""
from __future__ import annotations

import ast
import re
from collections import Counter
from dataclasses import dataclass, field
from itertools import islice
from typing import List, Optional, Tuple

MAX_HINT_LINES = 40
MAX_BLOCK_LINES = 1000
MAX_CANDIDATES = 200


def numbered(lines: List[str], first: int) -> str:
    """Source lines as tools show them. A tab ends the number, so that no space of the separator
    can be taken for indentation."""
    return "\n".join(f"{n:>5}\t{line}" for n, line in enumerate(lines, first))


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def _shift(have: List[str], want: List[str]) -> Optional[Tuple[str, str]]:
    """(prefix to drop, prefix to add) that turns `want` into `have`, or None."""
    shift: Optional[Tuple[str, str]] = None
    for h, w in zip(have, want):
        if h.strip() != w.strip():
            return None
        if not h.strip():
            continue
        hi, wi = _indent(h), _indent(w)
        if hi.endswith(wi):
            this = ("", hi[:len(hi) - len(wi)])
        elif wi.endswith(hi):
            this = (wi[:len(wi) - len(hi)], "")
        else:
            return None
        if shift is not None and this != shift:
            return None
        shift = this
    return shift


def _apply_shift(lines: List[str], shift: Tuple[str, str]) -> Optional[List[str]]:
    drop, add = shift
    out = []
    for line in lines:
        if line.strip():
            if not line.startswith(drop):
                return None
            line = add + line[len(drop):]
        out.append(line)
    return out


def replace_block(text: str, old: str, new: str) -> Tuple[Optional[str], int]:
    """Replace whole lines `old` by `new`. Returns (new text, matches), where 2 means two or more;
    the text is None unless exactly one place matches. An exact match wins over one that needs its indentation moved."""
    crlf = "\r\n" in text
    lines = text.split("\n")
    old_lines = old.replace("\r\n", "\n").split("\n")
    new_lines = new.replace("\r\n", "\n").split("\n")
    if len(old_lines) > 1 and old_lines[-1] == "":
        old_lines.pop()
        if new_lines[-1] == "":
            new_lines.pop()
    if not any(line.strip() for line in old_lines):
        return None, 0
    n = len(old_lines)
    if n > MAX_BLOCK_LINES:
        return None, 0
    # Compare whole slices, and stop at the second match: the file and the block are both untrusted input.
    file_right, old_right = [line.rstrip() for line in lines], [line.rstrip() for line in old_lines]
    starts = range(len(lines) - n + 1)
    found = [(i, ("", "")) for i in islice((i for i in starts if file_right[i:i + n] == old_right), 2)]
    if not found:
        file_bare, old_bare = [line.lstrip() for line in file_right], [line.lstrip() for line in old_right]
        same = islice((i for i in starts if file_bare[i:i + n] == old_bare), MAX_CANDIDATES)
        shifts = ((i, _shift(lines[i:i + n], old_lines)) for i in same)
        found = list(islice(((i, shift) for i, shift in shifts if shift is not None), 2))
    if len(found) != 1:
        return None, len(found)
    i, shift = found[0]
    body = _apply_shift(new_lines, shift)
    if body is None:
        return None, 0
    if crlf:
        body = [line + "\r" for line in body]
        if i + n == len(lines) and body and not lines[-1].endswith("\r"):
            body[-1] = body[-1][:-1]
    return "\n".join(lines[:i] + body + lines[i + n:]), 1


def writes_newlines_as_text(text: str) -> bool:
    """A one-line text with the two characters '\\n' in it, as models send when they escape a line break twice."""
    return "\n" not in text and "\\n" in text


def _parses(source: str) -> bool:
    try:
        ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return True


def replace_escaped(text: str, old: str, new: str) -> Optional[str]:
    """replace_block for Python source when `old` has its line breaks written as '\\n', or None.

    In `new` such a '\\n' may also belong to a string literal. Turning that one into a line break makes the
    file unparsable, so the result counts only if a file that parsed before still does."""
    if not writes_newlines_as_text(old):
        return None

    def decode(s: str) -> str:
        return s.replace("\\n", "\n").replace("\\t", "\t") if writes_newlines_as_text(s) else s

    changed, _ = replace_block(text, decode(old), decode(new))
    return changed if changed is not None and _parses(text) and _parses(changed) else None


def _widths(lines: List[str]) -> str:
    return ", ".join("-" if not line.strip() else f"{len(_indent(line))} tab(s)" if "\t" in _indent(line)
                     else str(len(_indent(line))) for line in lines)


def closest_lines(text: str, old: str) -> str:
    """The part of the file that shares most lines with `old`, introduced for an error message; '' if none does.
    Says so when only the indentation differs: a model shown just the lines sent the same edit again."""
    lines = text.replace("\r\n", "\n").split("\n")
    given = old.replace("\r\n", "\n").strip("\n").split("\n")
    want = [w.strip() for w in given][:MAX_HINT_LINES]
    wanted = Counter(w for w in want if w)
    stripped = [line.strip() for line in lines]
    best, best_at, n = (0, False), 0, len(want)
    for i in range(max(1, len(lines) - n + 1)):
        if not wanted.keys() & set(stripped[i:i + n]):
            continue
        score = (sum((Counter(stripped[i:i + n]) & wanted).values()), stripped[i] == want[0])
        if score > best:
            best, best_at = score, i
    if not best[0]:
        return ""
    found = lines[best_at:best_at + n]
    intro = "The closest lines are:"
    if len(given) == n and stripped[best_at:best_at + n] == want:
        intro = (f"Only the indentation differs from lines {best_at + 1}-{best_at + n}. Spaces before each line in the file: "
                 f"{_widths(found)}; in yours: {_widths(given)}. Use the file's indentation in the old and the new lines:")
    return f"{intro}\n{numbered(found, best_at + 1)}"


class PatchFormatError(ValueError):
    pass


@dataclass
class FilePatch:
    path: str
    hunks: List[Tuple[str, str]] = field(default_factory=list)  # (old block, new block)


_UPDATE = re.compile(r"^\*\*\* Update File: (.+)$")
_UNSUPPORTED = re.compile(r"^\*\*\* (Add File|Delete File|Move to)\b")


def _header_path(line: str) -> str:
    path = line[4:].split("\t")[0].strip()
    return path[2:] if path.startswith(("a/", "b/")) else path


def parse_loose_patch(diff: str) -> List[FilePatch]:
    """Read a patch by its content, ignoring hunk line numbers.

    Takes unified diffs whose '@@' lines have missing or wrong ranges or whose headers lack a/ and
    b/, and the '*** Begin Patch / *** Update File' format that some models write. Only changes to
    existing files: creating, deleting and renaming are refused.
    """
    files: List[FilePatch] = []
    old: List[str] = []
    new: List[str] = []

    def close() -> None:
        if old != new:
            if not files:
                raise PatchFormatError("a change appears before any file header")
            if not any(line.strip() for line in old):
                raise PatchFormatError("a hunk has no existing line to locate it by")
            files[-1].hunks.append(("".join(f"{x}\n" for x in old), "".join(f"{x}\n" for x in new)))
        old.clear()
        new.clear()

    lines = diff.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        update = _UPDATE.match(line)
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            close()
            before, after = _header_path(line), _header_path(lines[i + 1])
            if before != after:
                raise PatchFormatError("creating, deleting or renaming a file needs a complete git diff")
            files.append(FilePatch(after))
            i += 2
            continue
        if update:
            close()
            files.append(FilePatch(update.group(1).strip()))
        elif _UNSUPPORTED.match(line):
            raise PatchFormatError("only '*** Update File' sections are supported")
        elif line.startswith("@@") or line.startswith("*** ") or line.startswith("diff --git "):
            close()
        elif line.startswith("+"):
            new.append(line[1:])
        elif line.startswith("-"):
            old.append(line[1:])
        elif line.startswith(" "):
            old.append(line[1:])
            new.append(line[1:])
        elif line == "":
            # A context line that is blank, which models often write without its leading space.
            if (old or new) and any(rest[:1] in (" ", "+", "-") for rest in lines[i + 1:i + 2]):
                old.append("")
                new.append("")
        elif not line.startswith(("\\", "index ")):
            raise PatchFormatError(f"line {i + 1} does not start with ' ', '+' or '-'")
        i += 1
    close()
    files = [f for f in files if f.hunks]
    if not files:
        raise PatchFormatError("no change found")
    return files
