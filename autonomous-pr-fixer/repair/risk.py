"""Rule-based risk notes for a patch the gate has already admitted.

Risk never changes a verdict: the gate alone admits or refuses. It decides only whether a person is asked first
(`HUMAN_REVIEW=risky`), and tells a reviewer where to look. The rules are deliberately simple and err towards
asking. The size limits are judgement, not a measurement.
"""
from __future__ import annotations

import re
from typing import Dict, List, Sequence

from pydantic import BaseModel, Field

MAX_LOW_RISK_LINES = 60
MAX_LOW_RISK_FILES = 2
SENSITIVE_WORDS = frozenset("""
auth authentication authorization login password passwords passwd secret secrets token tokens credential credentials
crypto cryptography security permission permissions payment payments billing migration migrations
""".split())
RISKY_CALLS = re.compile(
    r"\b(eval|exec|os\.system|os\.popen|subprocess\.\w+|pickle\.loads?|marshal\.loads?|yaml\.load|shutil\.rmtree)\s*\("
    r"|shell\s*=\s*True|verify\s*=\s*False")
BROAD_EXCEPT = re.compile(r"^\s*except\s*(BaseException|Exception)?\s*(as\s+\w+\s*)?:")
PUBLIC_DEFINITION = re.compile(r"^\s*(?:async\s+def|def|class)\s+([A-Za-z]\w*)")


class Risk(BaseModel):
    level: str = Field("low", pattern="^(low|high)$")
    reasons: List[str] = Field(default_factory=list)


def _sides(diff: str) -> Dict[str, List[str]]:
    """Added and removed lines, without the file headers (a removed line can itself start with '--')."""
    out: Dict[str, List[str]] = {"+": [], "-": []}
    in_hunk = False
    for line in diff.splitlines():
        if line.startswith("diff --git"):
            in_hunk = False
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line[:1] in out:
            out[line[0]].append(line[1:])
    return out


def assess_risk(diff: str, changed_files: Sequence[str]) -> Risk:
    sides = _sides(diff)
    reasons: List[str] = []
    if not diff.strip() or not changed_files:
        reasons.append("the patch could not be read")
    for path in changed_files:
        words = set(re.split(r"[^a-z0-9]+", path.lower()))
        if words & SENSITIVE_WORDS:
            reasons.append(f"{path} looks security-, payment- or migration-related")
        if not path.endswith(".py"):
            reasons.append(f"{path} is not Python source (configuration, build or data)")
    if re.search(r"^(new file mode|deleted file mode|rename from) ", diff, re.MULTILINE):
        reasons.append("a file is added, deleted or renamed")
    if len(changed_files) > MAX_LOW_RISK_FILES:
        reasons.append(f"{len(changed_files)} files change")
    size = len(sides["+"]) + len(sides["-"])
    if size > MAX_LOW_RISK_LINES:
        reasons.append(f"{size} lines change")
    kept = {line.strip() for line in sides["+"]}
    changed = [m.group(1) for line in sides["-"] if (m := PUBLIC_DEFINITION.match(line)) and line.strip() not in kept]
    if changed:
        reasons.append(f"public definitions change or disappear: {', '.join(dict.fromkeys(changed))}")
    if any(RISKY_CALLS.search(line) for line in sides["+"]):
        reasons.append("it adds a call that runs commands or code, deletes files, or weakens a check")
    if any(BROAD_EXCEPT.match(line) for line in sides["+"]):
        reasons.append("it adds a broad except, which can hide errors")
    return Risk(level="high" if reasons else "low", reasons=reasons[:10])
