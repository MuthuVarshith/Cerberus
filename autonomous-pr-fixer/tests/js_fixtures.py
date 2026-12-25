"""Small JavaScript and TypeScript projects with one bug: merge() drops the end of a contained interval."""
from __future__ import annotations

import json
import os
import subprocess
from typing import Dict

TITLE = "merge() loses the end of an interval that contains the next one"
BODY = "`merge([[1, 10], [2, 3]])` returns `[[1, 3]]`. It should return `[[1, 10]]`."

SOURCE = """export function merge(intervals%(typed)s) {
  const sorted = [...intervals].sort((a, b) => a[0] - b[0]);
  const out%(typed)s = [];
  for (const [start, end] of sorted) {
    const last = out[out.length - 1];
    if (last && start <= last[1]) {
      last[1] = end;
    } else {
      out.push([start, end]);
    }
  }
  return out;
}

export function total(intervals%(typed)s) {
  return merge(intervals).reduce((sum, [start, end]) => sum + end - start, 0);
}
"""
BUGGY = "      last[1] = end;\n"
FIXED = "      last[1] = Math.max(last[1], end);\n"
WRONG = "      last[1] = Math.min(last[1], end);\n"
BREAKS = "      last[1] = 10;\n"

SUITE = """%(imports)s
describe('intervals', () => {
  it('joins overlapping intervals', () => { %(check1)s });
  it('adds up the lengths', () => { %(check2)s });
});
"""
REPRO = """%(imports)s
it('keeps the end of the outer interval', () => { %(check)s });
"""
NODE_IMPORTS = "import { describe, it } from 'node:test';\nimport assert from 'node:assert/strict';\n"


def _expect(call: str, value: str) -> str:
    return f"expect({call}).toEqual({value});"


def _assert(call: str, value: str) -> str:
    return f"assert.deepEqual({call}, {value});"


class Project:
    """One project layout: its files, its reproduction test, and patches to it."""

    def __init__(self, runner: str):
        self.runner = runner
        ts = runner == "vitest"
        ext = "ts" if ts else "js"
        self.source = f"src/intervals.{ext}"
        module = "../src/intervals" + ("" if ts else ".js")
        check = _expect if runner in ("jest", "vitest") else _assert
        imports = f"import {{ merge, total }} from '{module}';\n"
        manifest: Dict[str, object] = {"name": "intervals", "version": "1.0.0", "type": "module"}
        if runner == "node":
            imports = NODE_IMPORTS + imports
            manifest["scripts"] = {"test": "node --test"}
        elif runner == "mocha":
            imports = "import assert from 'node:assert/strict';\n" + imports
            manifest.update(scripts={"test": "mocha"}, devDependencies={"mocha": "^11.0.0"})
        elif runner == "jest":
            manifest.update(scripts={"test": "node --experimental-vm-modules node_modules/jest/bin/jest.js"}, devDependencies={"jest": "^30.0.0"})
        else:
            imports = "import { describe, expect, it } from 'vitest';\n" + imports
            manifest.update(scripts={"test": "vitest run"}, devDependencies={"vitest": "^3.0.0"})
        self.test_path = f"test/intervals.test.{ext}"
        self.files = {
            "package.json": json.dumps(manifest, indent=2) + "\n",
            ".gitignore": "node_modules/\n",
            self.source: SOURCE % {"typed": ": [number, number][]" if ts else ""},
            self.test_path: SUITE % {"imports": imports, "check1": check("merge([[1, 4], [3, 6]])", "[[1, 6]]"),
                                     "check2": check("total([[1, 4], [3, 6], [8, 9]])", "6")},
        }
        self.reproduction = REPRO % {"imports": imports.replace("merge, total", "merge"), "check": check("merge([[1, 10], [2, 3]])", "[[1, 10]]")}
        self.reproduction_name = f"repro.test.{ext}"

    def write(self, root: str) -> str:
        repo = os.path.join(root, f"{self.runner}-project")
        for path, text in self.files.items():
            full = os.path.join(repo, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                     ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base"]):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
        return repo

    def patch(self, replacement: str, extra_files: Dict[str, str] = {}) -> str:
        lines = self.files[self.source].splitlines(keepends=True)
        n = lines.index(BUGGY)
        diff = (f"--- a/{self.source}\n+++ b/{self.source}\n@@ -{n},3 +{n},3 @@\n {lines[n - 1]}-{BUGGY}+{replacement} {lines[n + 1]}")
        for path, text in extra_files.items():
            body = text.splitlines(keepends=True)
            diff += f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(body)} @@\n" + "".join(f"+{line}" for line in body)
        return diff
