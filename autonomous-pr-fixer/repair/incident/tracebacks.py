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
FRAME = re.compile(r'^\s+File "([^"\n]+)", line (\d+), in ([\w.<>]+)\s*$')
EXCEPTION = re.compile(r"^([A-Za-z_][\w.]*(?:<locals>\.[\w.]+)*)(?::\s?(.*))?$")
LOG_LEVELS = {"TRACE", "DEBUG", "INFO", "NOTICE", "WARN", "WARNING", "ERROR", "CRITICAL", "FATAL"}
GROUP_START = re.compile(r"^\s*\+ Exception Group Traceback")   # Python 3.11 exception groups draw a margin of | and +
GROUP_MARGIN = re.compile(r"^\s*[|+] ?")
GROUP_MEMBERS = re.compile(r"^\s*\+-\+-")
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?")
CHAIN = ("The above exception was the direct cause", "During handling of the above exception")
INSTALLED = re.compile(r"(^|/)(site-packages|dist-packages|python\d(\.\d+)?|python\d+/lib)/|^<", re.I)
# Bounded and anchored: a long word in a log must not make the search quadratic.
EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}\.[\w.-]{1,255}")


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


def strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def _plain_lines(text: str) -> List[str]:
    """Log lines, with JSON log records unfolded and the margin of exception groups removed."""
    out: List[str] = []
    in_group = False
    for line in text.splitlines():
        if line.startswith("{") and (START in line or '"log"' in line):
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                record = None
            found = next((s for s in strings(record) if START in s), "")
            if found:
                stamp = TIMESTAMP.search(line)
                out.append(stamp.group(0) if stamp else "")
            elif isinstance(record, dict) and isinstance(record.get("log"), str):
                found = record["log"]   # Docker writes one record per line of output
            if found:
                out += _plain_lines(found)
                continue
        in_group = bool(GROUP_START.match(line) or (in_group and GROUP_MARGIN.match(line)))
        out.append(line if not in_group or GROUP_MEMBERS.match(line) else GROUP_MARGIN.sub("", line, count=1))
    return out


def cut(text: str, limit: int) -> str:
    """Shorten text without leaving half of a secret that `clean` would no longer recognise."""
    return text if len(text) <= limit else clean(text[:limit + 5000])[:limit]


def _parse_one(lines: Sequence[str], start: int) -> Tuple[Optional[Crash], int]:
    """The traceback whose header is at `start`, and the index after it."""
    offset = lines[start].index(START)

    # Container and syslog prefixes repeat on every line with the same width; a prefix on the header alone does not.
    # An indented traceback has its indentation as the prefix.
    prefixed = bool(offset) and start + 1 < len(lines) and bool(FRAME.match(lines[start + 1][offset:])) \
        and (lines[start][:offset].isspace() or not FRAME.match(lines[start + 1]))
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
                frames[-1].code = cut(text, 300)
        else:
            m = EXCEPTION.match(line)
            if frames and m and m.group(1) not in LOG_LEVELS:
                return Crash(m.group(1), cut((m.group(2) or "").strip(), 500), frames), i + 1
            return None, i   # cut off or interleaved with other output
        i += 1
    return None, i


def find_crashes(text: str) -> List[Crash]:
    lines = _plain_lines(text)
    crashes: List[Crash] = []
    stamp, chained, member, i = "", False, False, 0
    while i < len(lines):
        line = lines[i]
        seen = TIMESTAMP.search(line)
        if seen:
            stamp = seen.group(0)
        if any(c in line for c in CHAIN):
            chained = True
        if GROUP_MEMBERS.match(line):
            member = True
        if START not in line:
            i += 1
            continue
        crash, i = _parse_one(lines, i)
        if crash is None:
            chained = member = False
            continue
        crash.timestamp = stamp
        if member and crashes:   # the exceptions inside a group are the crashes, not the group around them
            crashes.pop()
        elif chained and crashes:   # one event: keep what surfaced, remember what caused it
            crash.caused_by = crashes.pop().exception
        chained = member = False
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
    named: dict = {}
    for f in files:
        named.setdefault(f.rsplit("/", 1)[-1], []).append(f)
    groups: dict = {}
    for crash in crashes:
        for f in crash.frames:
            if f.path not in known:
                known[f.path] = repo_path(f.path, named.get(f.path.rsplit("/", 1)[-1], []))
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
