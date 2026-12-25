"""Workspace editing: apply_patch (unified diff), edit_file (exact replacement), reset_workspace.

Edits land in the agent's own workspace only. They are proposals: the gate re-applies the
final diff to a fresh clone of the base commit and judges it there.
"""
from __future__ import annotations

from typing import Any, Dict, List

from pydantic import BaseModel, Field

from harness.diff_utils import DiffUtils
from repair.tools.base import (
    INVALID_ARGUMENT, NOT_FOUND, PATCH_APPLY_FAILED, Tool, ToolContext, ToolError, check_writable,
)
from repair.tools.edits import (
    PatchFormatError, closest_lines, parse_loose_patch, replace_block, replace_escaped, writes_newlines_as_text,
)
from repair.tools.files import MAX_FILE_BYTES


def validate_diff_paths(diff: str) -> list:
    """Every path a diff touches must pass the write policy. Returns the target files."""
    forbidden = DiffUtils.forbidden_targets(diff)
    if forbidden:
        raise ToolError("PERMISSION_DENIED", f"Patch targets protected paths: {', '.join(forbidden)}")
    targets = DiffUtils.parse_targeted_files(diff)
    if not targets:
        raise ToolError(INVALID_ARGUMENT, "Not a unified diff: no '--- a/<path>' / '+++ b/<path>' headers found.")
    return [check_writable(t) for t in targets]


def apply_loose_patch(ctx: ToolContext, diff: str) -> List[str]:
    """Apply a patch by locating its hunks by content. All files change, or none does."""
    pending: Dict[str, str] = {}
    for patch in parse_loose_patch(diff):
        path = check_writable(patch.path)
        text = pending.get(path)
        if text is None:
            try:
                data = ctx.sandbox.read_bytes(path, max_bytes=MAX_FILE_BYTES + 1)
            except (FileNotFoundError, IsADirectoryError):
                raise PatchFormatError(f"{path} is not an existing file") from None
            if len(data) > MAX_FILE_BYTES:
                raise PatchFormatError(f"{path} is too large to edit")
            text = data.decode("utf-8")
        for n, (old, new) in enumerate(patch.hunks, 1):
            changed, count = replace_block(text, old, new)
            if changed is None:
                hint = "" if count else closest_lines(text, old)
                raise PatchFormatError(f"the lines of hunk {n} occur {'more than once' if count else '0 times'} in {path}"
                                       + (f". {hint}" if hint else ""))
            text = changed
        pending[path] = text
    for path, text in pending.items():
        ctx.sandbox.write_file(path, text)
    return list(pending)


class ApplyPatchInput(BaseModel):
    diff: str = Field(min_length=10, max_length=100_000, description="Unified diff with a/ and b/ paths, applied with git apply")


class ApplyPatch(Tool):
    name = "apply_patch"
    description = ("Apply a unified diff to the workspace (git apply). Source files only: tests, .cerberus, .git, "
                   ".github and .cerberus.yml are refused. Prefer edit_file for small changes.")
    Input = ApplyPatchInput
    runs_in_sandbox = True

    def run(self, ctx: ToolContext, args: ApplyPatchInput) -> Dict[str, Any]:
        diff = DiffUtils.extract_diff_from_markdown(args.diff)
        located = False
        try:
            targets = validate_diff_paths(diff)
            res = DiffUtils.apply_diff_to_sandbox(ctx.sandbox, diff)
            failure = None if res.success else ToolError(PATCH_APPLY_FAILED, res.error[:400])
        except ToolError as exc:
            if exc.code != INVALID_ARGUMENT:
                raise
            failure = exc
        if failure is not None:
            try:
                targets = apply_loose_patch(ctx, diff)
                located = True
            except (PatchFormatError, UnicodeDecodeError) as exc:
                raise ToolError(failure.code, f"{failure.message}\nLocating the hunks by content failed too: "
                                              f"{str(exc)[:3000]}\nedit_file needs no patch format.") from None
        for t in targets:
            ctx.note(ctx.files_edited, t)
        ctx.invalidate_index()
        out: Dict[str, Any] = {"applied": True, "files": targets}
        if located:
            out["note"] = "The hunks were located by content, not by line number; check git_diff."
        return out


class EditFileInput(BaseModel):
    path: str = Field(description="Repository-relative source file")
    old_text: str = Field(description="Exact text to replace, without the line numbers read_file adds; must "
                                      "occur exactly once. Empty string creates a new file.")
    new_text: str = Field(description="Replacement text")


class EditFile(Tool):
    name = "edit_file"
    description = ("Replace one exact, unique occurrence of old_text with new_text in a source file "
                   "(or create a new file when old_text is empty). Tests and infrastructure files are refused.")
    Input = EditFileInput

    def run(self, ctx: ToolContext, args: EditFileInput) -> Dict[str, Any]:
        path = check_writable(args.path)
        sb = ctx.sandbox
        try:
            data = sb.read_bytes(path, max_bytes=MAX_FILE_BYTES + 1)
            exists = True
        except FileNotFoundError:
            data, exists = b"", False
        if not exists:
            if args.old_text:
                raise ToolError(NOT_FOUND, f"{path} does not exist; pass an empty old_text to create it.")
            sb.write_file(path, args.new_text)
            ctx.note(ctx.files_edited, path)
            ctx.invalidate_index()
            return {"path": path, "created": True}
        if len(data) > MAX_FILE_BYTES:
            raise ToolError(INVALID_ARGUMENT, f"{path} is too large to edit.")
        if not args.old_text and data:
            raise ToolError(INVALID_ARGUMENT, f"{path} exists; old_text must not be empty.")
        text = data.decode("utf-8")
        old, new = args.old_text, args.new_text
        if "\r\n" in text and "\r\n" not in old:
            old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
        count = text.count(old)
        if count == 0:
            moved, count = replace_block(text, old, new)
            how = "correcting its indentation, and new_text was moved the same way"
            if moved is None and count == 0 and path.endswith(".py"):
                moved = replace_escaped(text, args.old_text, args.new_text)
                how = "reading the characters \\n as line breaks, in new_text too"
            if moved is not None:
                sb.write_file(path, moved)
                ctx.note(ctx.files_edited, path)
                ctx.invalidate_index()
                return {"path": path, "replaced": True,
                        "note": f"old_text matched after {how}; check git_diff."}
        if count != 1:
            hint = "" if count else closest_lines(text, old)
            if count == 0 and writes_newlines_as_text(args.old_text):
                hint = f"It has the characters \\n where line breaks belong; send real line breaks. {hint}".rstrip()
            raise ToolError(INVALID_ARGUMENT if count else NOT_FOUND,
                            f"old_text occurs {count} times in {path}; it must occur exactly once (include more context)."
                            + (f" {hint}"[:3000] if hint else ""))
        sb.write_file(path, text.replace(old, new, 1))
        ctx.note(ctx.files_edited, path)
        ctx.invalidate_index()
        return {"path": path, "replaced": True}


class NoInput(BaseModel):
    pass


class ResetWorkspace(Tool):
    name = "reset_workspace"
    description = ("Discard every change you have made, new files included, and return the workspace to the base commit. "
                   "The reproduction test is kept. This cannot be undone; use it when a refused patch took the wrong approach.")
    Input = NoInput
    runs_in_sandbox = True

    def run(self, ctx: ToolContext, args: NoInput) -> Dict[str, Any]:
        DiffUtils.rollback(ctx.sandbox)
        ctx.invalidate_index()
        return {"reset": True}
