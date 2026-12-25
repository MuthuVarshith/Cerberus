"""edit_file and apply_patch when a model's text is right but its layout is not.

The shapes come from rejected calls recorded in the evaluation run roadmap-gptoss20b-run1.
"""
from __future__ import annotations

import pytest

from harness.docker_sandbox import ISOLATION_HOST_UNSAFE, Sandbox
from repair.tools import build_registry
from repair.tools.base import NOT_FOUND, PERMISSION_DENIED, ToolContext
from repair.tools.edits import PatchFormatError, closest_lines, parse_loose_patch, replace_block, replace_escaped
from tests import repair_fixtures as fx

SRC = '''def merge(intervals):
    result = []
    for start, end in sorted(intervals):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], end)
        else:
            result.append((start, end))
    return result
'''
FIXED = SRC.replace("(result[-1][0], end)", "(result[-1][0], max(result[-1][1], end))")
IF, OLD_LINE = "if result and start <= result[-1][1]:", "result[-1] = (result[-1][0], end)"
NEW_LINE = "result[-1] = (result[-1][0], max(result[-1][1], end))"


@pytest.mark.parametrize("first,second", [("", "    "), (" " * 10, " " * 14), (" " * 4, " " * 8)])
def test_a_shared_indentation_error_is_corrected(first, second):
    old, new = (f"{first}{IF}\n{second}{line}" for line in (OLD_LINE, NEW_LINE))
    assert replace_block(SRC, old, new) == (FIXED, 1)


def test_uneven_indentation_and_different_text_do_not_match():
    assert replace_block(SRC, f"{IF}\n{OLD_LINE}", "x") == (None, 0)
    assert replace_block(SRC, f"    {IF}\n        result[-1] = (result[-1][0], finish)", "x") == (None, 0)


def test_line_breaks_written_as_text_are_read_as_line_breaks():
    old, new = (rf"        {IF}\n            {line}" for line in (OLD_LINE, NEW_LINE))  # as in roadmap-gptoss20b-run2
    assert replace_escaped(SRC, old, new) == FIXED
    assert replace_escaped(SRC, old, new.replace(r"\n", "\n")) == FIXED
    assert replace_escaped(SRC, OLD_LINE, NEW_LINE) is None  # nothing to decode
    assert replace_escaped("no python here\n" + SRC, old, new) is None  # no way to tell whether the result is right


def test_a_backslash_n_inside_a_string_is_not_broken_up():
    src = 'def show(a, b):\n    text = a\n    return text\n'
    assert replace_escaped(src, r"    text = a\n    return text", r"    text = a + '\n' + b\n    return text") is None


def test_an_ambiguous_block_is_refused_and_an_exact_one_wins():
    text = "if a:\n    x = 1\nif b:\n    x = 1\n"
    assert replace_block(text, "  x = 1", "  x = 2") == (None, 2)
    assert replace_block("x = 1\nif b:\n    x = 1\n", "x = 1\n", "x = 2\n") == ("x = 2\nif b:\n    x = 1\n", 1)


def test_new_text_that_cannot_move_left_is_refused():
    assert replace_block("a = 1\n", "    a = 1", "b = 1") == (None, 0)


def test_windows_line_endings_are_kept():
    text = SRC.replace("\n", "\r\n")
    assert replace_block(text, f"  {OLD_LINE}", f"  {NEW_LINE}") == (FIXED.replace("\n", "\r\n"), 1)


def test_closest_lines_quotes_the_file():
    hint = closest_lines(SRC, f"{IF}\n    result[-1] = something_else")
    assert hint.splitlines()[:2] == ["The closest lines are:", f"    4\t        {IF}"]
    assert closest_lines(SRC, "nothing like it") == ""


@pytest.mark.parametrize("old,mine", [(f"  {IF}\n   {OLD_LINE}\n", "2, 3"), (f"\t{IF}\n\t\t{OLD_LINE}", "1 tab(s), 2 tab(s)")])
def test_a_refusal_says_when_only_the_indentation_differs(old, mine):
    assert replace_block(SRC, old, "x") == (None, 0)
    hint = closest_lines(SRC, old)
    assert hint.startswith("Only the indentation differs from lines 4-5.") and f"in the file: 8, 12; in yours: {mine}." in hint


BODY = f"         {IF}\n-            {OLD_LINE}\n+            {NEW_LINE}\n         else:\n"


@pytest.mark.parametrize("diff", [
    f"--- a/m.py\n+++ b/m.py\n@@\n{BODY}",
    f"--- a/m.py\n+++ b/m.py\n@@ def merge(intervals):\n{BODY}",
    f"--- m.py\n+++ m.py\n@@ -4,9 +4,9 @@\n{BODY}",
    f"*** Begin Patch\n*** Update File: m.py\n@@\n{BODY}*** End Patch",
])
def test_patch_formats_models_write(diff):
    (patch,) = parse_loose_patch(diff)
    (hunk,) = patch.hunks
    assert patch.path == "m.py" and replace_block(SRC, *hunk) == (FIXED, 1)


def test_a_hunk_that_only_deletes_leaves_no_blank_line():
    (patch,) = parse_loose_patch("--- a/m.py\n+++ b/m.py\n@@\n a = 1\n-b = 2\n c = 3\n")
    assert replace_block("a = 1\nb = 2\nc = 3\n", *patch.hunks[0]) == ("a = 1\nc = 3\n", 1)
    (patch,) = parse_loose_patch("--- a/m.py\n+++ b/m.py\n@@\n-b = 2\n")
    assert replace_block("a = 1\nb = 2\nc = 3\n", *patch.hunks[0]) == ("a = 1\nc = 3\n", 1)


@pytest.mark.parametrize("diff", [
    "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+x = 1\n",
    "--- a/old.py\n+++ b/new.py\n@@\n-x = 1\n+x = 2\n",
    "*** Begin Patch\n*** Delete File: m.py\n*** End Patch",
    "*** Begin Patch\n*** Add File: m.py\n+x = 1\n*** End Patch",
    "--- a/m.py\n+++ b/m.py\n@@\n+x = 1\n",
    "-x = 1\n+x = 2\n",
    "just some words\n",
])
def test_patches_that_cannot_be_located_are_refused(diff):
    with pytest.raises(PatchFormatError):
        parse_loose_patch(diff)


@pytest.fixture()
def ctx(tmp_path):
    sb = Sandbox(base_dir=fx.make_repo(str(tmp_path)), isolation=ISOLATION_HOST_UNSAFE, timeout_sec=60)
    sb.ensure_harness_dir()
    yield ToolContext(sandbox=sb, timeout_seconds=30)
    sb.destroy()


LOOSE = "*** Begin Patch\n*** Update File: {}\n@@\n{}*** End Patch\n"
CHANGE = f"-{fx.OLD}" + "".join(f"+{line}\n" for line in fx.GOOD.splitlines())


def test_the_tools_apply_what_can_be_located_and_say_so(ctx):
    reg = build_registry()
    before = ctx.sandbox.read_file("calc/rates.py")
    want = before.replace(fx.OLD, fx.GOOD)
    out = reg.execute(ctx, "apply_patch", {"diff": LOOSE.format("calc/rates.py", CHANGE)})
    assert out.ok and "by content" in out.payload["note"] and ctx.sandbox.read_file("calc/rates.py") == want
    ctx.sandbox.write_file("calc/rates.py", before)
    pad = {k: "".join(f"  {line}\n" for line in v.splitlines())
           for k, v in (("old_text", fx.OLD), ("new_text", fx.GOOD))}
    out = reg.execute(ctx, "edit_file", {"path": "calc/rates.py", **pad})
    assert out.ok and "indentation" in out.payload["note"] and ctx.sandbox.read_file("calc/rates.py") == want


@pytest.mark.parametrize("path", ["tests/test_rates.py", ".cerberus/test_reproduce.py", ".github/workflows/ci.yml",
                                  ".cerberus.yml", "../outside.py", "/etc/hosts"])
def test_every_patch_format_obeys_the_write_policy(ctx, path):
    out = build_registry().execute(ctx, "apply_patch", {"diff": LOOSE.format(path, CHANGE)})
    assert out.error_code == PERMISSION_DENIED


def test_a_patch_changes_all_its_files_or_none(ctx):
    before = ctx.sandbox.read_file("calc/rates.py")
    second = "*** Update File: calc/fmt.py\n@@\n-no such line\n+x\n*** End Patch\n"
    diff = LOOSE.format("calc/rates.py", CHANGE).replace("*** End Patch\n", second)
    out = build_registry().execute(ctx, "apply_patch", {"diff": diff})
    assert not out.ok and "hunk 1 occur 0 times in calc/fmt.py" in out.error_message + out.payload["message"]
    assert ctx.sandbox.read_file("calc/rates.py") == before


def test_a_failed_edit_quotes_the_closest_lines_and_is_recorded(ctx):
    out = build_registry().execute(ctx, "edit_file", {
        "path": "calc/rates.py", "old_text": fx.OLD + "    unrelated()\n", "new_text": "x"})
    assert out.error_code == NOT_FOUND and "\t" + fx.OLD.rstrip() in out.payload["message"]
    assert out.error_message.startswith("old_text occurs 0 times")


def test_edit_file_reads_line_breaks_written_as_text(ctx):
    before = ctx.sandbox.read_file("calc/rates.py")
    line = next(x for x in before.splitlines() if x.startswith("def "))
    follow = before.splitlines()[before.splitlines().index(line) + 1]
    reg = build_registry()
    out = reg.execute(ctx, "edit_file", {"path": "calc/rates.py", "old_text": rf"{line}\n    no_such_line()", "new_text": "x"})
    assert out.error_code == NOT_FOUND and "send real line breaks" in out.payload["message"]
    assert ctx.sandbox.read_file("calc/rates.py") == before
    out = reg.execute(ctx, "edit_file", {"path": "calc/rates.py", "old_text": rf"{line}\n{follow}",
                                         "new_text": rf"{line}\n    marker = 1\n{follow}"})
    assert out.ok and "line breaks" in out.payload["note"]
    assert ctx.sandbox.read_file("calc/rates.py") == before.replace(line + "\n", line + "\n    marker = 1\n", 1)
