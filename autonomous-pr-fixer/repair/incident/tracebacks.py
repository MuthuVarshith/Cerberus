"""Find Python tracebacks in a log and group those that are the same crash."""
from __future__ import annotations

import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterator, List, Optional, Sequence, Tuple

MAX_LOG_BYTES = 50 * 1024 * 1024   # the newest part of a larger log is read
START = "Traceback (most recent call last):"
FRAME = re.compile(r'^\s+File "([^"\n]+)", line (\d+), in (.+)$')
EXCEPTION = re.compile(r"^([A-Za-z_][\w.]*)(?::\s?(.*))?$")
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?")
CHAIN = ("The above exception was the direct cause", "During handling of the above exception")
INSTALLED = re.compile(r"(^|/)(site-packages|dist-packages|python\d(\.\d+)?)/|^<")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


@dataclass
class Frame:
    path: str        # as logged
    line: int
    function: str
    code: str = ""
    repo_path: Optional[str] = None


@dataclass
class Crash:
    exception: str
    message: str
    frames: List[Frame]
    timestamp: str = ""
    caused_by: str = ""      # the exception this one was raised from, when the log shows it


@dataclass
class CrashGroup:
    exception: str
    count: int
    first_seen: str
    last_seen: str
    sample: Crash            # the newest occurrence
    messages: List[str] = field(default_factory=list)

    @property
    def repo_frames(self) -> List[Frame]:
        return [f for f in self.sample.frames if f.repo_path]


def read_log(path: str) -> Tuple[str, bool]:
    """(text, truncated)."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > MAX_LOG_BYTES:
            f.seek(size - MAX_LOG_BYTES)
        return f.read(MAX_LOG_BYTES).decode("utf-8", errors="replace"), size > MAX_LOG_BYTES


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _plain_lines(text: str) -> List[str]:
    """Log lines, with the traceback of a JSON log record unfolded into lines of its own."""
    out: List[str] = []
    for line in text.splitlines():
        if line.startswith("{") and START in line:
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                record = None
            if record is not None:
                found = next((s for s in _strings(record) if START in s), "")
                stamp = TIMESTAMP.search(line)
                out.append(stamp.group(0) if stamp else "")
                out += found.splitlines()
                continue
        out.append(line)
    return out


def _parse_one(lines: Sequence[str], start: int) -> Tuple[Optional[Crash], int]:
    """The traceback whose header is at `start`, and the index after it."""
    offset = lines[start].index(START)

    # Container and syslog prefixes repeat on every line with the same width; a prefix on the header alone does not.
    prefixed = bool(offset) and start + 1 < len(lines) and bool(FRAME.match(lines[start + 1][offset:])) \
        and not FRAME.match(lines[start + 1])
    frames: List[Frame] = []
    i = start + 1
    while i < len(lines):
        line = lines[i][offset:] if prefixed else lines[i]
        m = FRAME.match(line)
        if m:
            frames.append(Frame(m.group(1).replace("\\", "/"), int(m.group(2)), m.group(3)))
        elif line[:1].isspace():
            text = line.strip()
            if frames and not frames[-1].code and text.strip("~^ "):
                frames[-1].code = text[:300]
        else:
            m = EXCEPTION.match(line)
            if frames and m:
                return Crash(m.group(1), (m.group(2) or "").strip()[:500], frames), i + 1
            return None, i   # cut off or interleaved with other output
        i += 1
    return None, i


def find_crashes(text: str) -> List[Crash]:
    lines = _plain_lines(text)
    crashes: List[Crash] = []
    stamp, chained, i = "", False, 0
    while i < len(lines):
        line = lines[i]
        seen = TIMESTAMP.search(line)
        if seen:
            stamp = seen.group(0)
        if any(c in line for c in CHAIN):
            chained = True
        if START not in line:
            i += 1
            continue
        crash, i = _parse_one(lines, i)
        if crash is None:
            chained = False
            continue
        crash.timestamp = stamp
        if chained and crashes:   # one event: keep what surfaced, remember what caused it
            crash.caused_by = crashes.pop().exception
        chained = False
        crashes.append(crash)
    return crashes


def repo_path(logged: str, files: Sequence[str]) -> Optional[str]:
    """The repository file a logged path refers to; the deployed prefix (/app/, C:/srv/) is unknown."""
    if INSTALLED.search(logged):
        return None
    best = None
    for f in files:
        for tail in (f, f[4:] if f.startswith("src/") else f):
            if (logged == tail or logged.endswith("/" + tail)) and (best is None or len(f) > len(best)):
                best = f
    return best


def group_crashes(crashes: Sequence[Crash], files: Sequence[str]) -> List[CrashGroup]:
    """Same exception through the same repository functions is the same crash. Most frequent first."""
    known = {}
    groups: dict = {}
    for crash in crashes:
        for f in crash.frames:
            if f.path not in known:
                known[f.path] = repo_path(f.path, files)
            f.repo_path = known[f.path]
        route = tuple((f.repo_path, f.function) for f in crash.frames if f.repo_path)
        key = (crash.exception, route or tuple((f.path, f.function) for f in crash.frames[-1:]))
        groups.setdefault(key, []).append(crash)
    out = []
    for members in groups.values():
        messages = [m for m, _n in Counter(c.message for c in members if c.message).most_common(3)]
        out.append(CrashGroup(members[-1].exception, len(members), members[0].timestamp, members[-1].timestamp,
                              members[-1], messages))
    return sorted(out, key=lambda g: -g.count)


def clean(text: str) -> str:
    """Remove secrets and e-mail addresses. Other personal data in an exception message is not recognised."""
    from repair.observability.langfuse import redact

    return EMAIL.sub("[EMAIL]", redact(text))
