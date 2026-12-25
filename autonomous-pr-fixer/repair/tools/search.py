"""search_code, find_symbol, find_references: lexical and AST lookups reusing retrieval/ (no vector search)."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from retrieval.lexical_search import LexicalSearch
from repair.tools.base import INVALID_ARGUMENT, Tool, ToolContext, ToolError
from repair.tools.edits import numbered
from repair.tools.files import read_lines

SEARCHABLE_EXTENSIONS = (".py", ".md", ".rst", ".txt", ".toml", ".cfg", ".ini", ".yml", ".yaml", ".json")


def _enclosing_symbol(ctx: ToolContext, path: str, line: int) -> Optional[str]:
    if not path.endswith(ctx.language.extensions):
        return None
    fi = ctx.index().file_indexes.get(path)
    if not fi:
        return None
    best = None
    for s in fi.symbols:
        if s.line_start <= line <= s.line_end and (best is None or s.line_start >= best.line_start):
            best = s
    return best.qualified_name if best else None


def _context(ctx: ToolContext, path: str, line: int, radius: int) -> str:
    try:
        lines = read_lines(ctx, path)
    except ToolError:
        return ""
    lo, hi = max(1, line - radius), min(len(lines), line + radius)
    return numbered(lines[lo - 1:hi], lo)


class SearchCodeInput(BaseModel):
    query: str = Field(min_length=2, max_length=200, description="Literal text: identifier, error message, keyword")
    file_extension: str = Field(".py", description=f"One of {', '.join(SEARCHABLE_EXTENSIONS)}")
    max_results: int = Field(20, ge=1, le=50)
    context_lines: int = Field(2, ge=0, le=5)


class SearchCode(Tool):
    name = "search_code"
    description = ("Case-insensitive literal search over repository files. Returns file, line, matching text, "
                   "a few lines of context and the enclosing function/class when known.")
    Input = SearchCodeInput

    def run(self, ctx: ToolContext, args: SearchCodeInput) -> Dict[str, Any]:
        extension = "." + args.file_extension.strip().lower().lstrip("*.")  # "py" and "*.py" mean ".py"
        allowed = SEARCHABLE_EXTENSIONS + tuple(e for e in ctx.language.extensions if e not in SEARCHABLE_EXTENSIONS)
        everything = not args.file_extension and ctx.language.name != "python"  # the default in the other languages
        if extension not in allowed and not everything:
            raise ToolError(INVALID_ARGUMENT, f"file_extension must be one of {allowed}")
        matches = LexicalSearch(ctx.sandbox.workspace_dir).search(
            args.query, file_extension=ctx.language.extensions if everything else extension, max_matches=args.max_results + 1,
        )
        return {
            "query": args.query,
            "matches": [
                {
                    "file": m.file_path,
                    "line": m.line_number,
                    "text": m.line_content[:300],
                    "symbol": _enclosing_symbol(ctx, m.file_path, m.line_number),
                    "context": _context(ctx, m.file_path, m.line_number, args.context_lines) if args.context_lines else "",
                }
                for m in matches[:args.max_results]
            ],
            "truncated": len(matches) > args.max_results,
        }


class FindSymbolInput(BaseModel):
    name: str = Field(min_length=1, max_length=200, description="Function, class, method ('Class.method') or module ('pkg.mod') name")
    kind: Optional[str] = Field(None, description="Optional filter: function | class | method | module")


class FindSymbol(Tool):
    name = "find_symbol"
    description = ("Locate definitions of a Python function, class, method or module by exact name. Returns up to 20 "
                   "matches with file, line range and the first 60 lines of source; read the rest with read_file.")
    Input = FindSymbolInput

    def run(self, ctx: ToolContext, args: FindSymbolInput) -> Dict[str, Any]:
        kind = (args.kind or "").lower() or None
        if kind not in (None, "function", "class", "method", "module"):
            raise ToolError(INVALID_ARGUMENT, "kind must be function, class, method or module")
        idx = ctx.index()
        results: List[Dict[str, Any]] = []
        if kind in (None, "module"):
            for path in ctx.language.module_files(args.name, sorted(idx.file_indexes)):
                defined = [s.qualified_name for s in idx.file_indexes[path].symbols]
                if len(defined) > 40:
                    defined[40:] = [f"... {len(defined) - 40} more"]
                results.append({"symbol": args.name, "kind": "module", "file": path, "start_line": 1,
                                "end_line": None, "context": "defines: " + ", ".join(defined)})
        if kind != "module":
            for fi in idx.file_indexes.values():
                for s in fi.symbols:
                    if not f".{s.qualified_name}".endswith(f".{args.name}"):
                        continue
                    if kind and s.kind != kind:
                        continue
                    span = min(s.line_end, s.line_start + 59)
                    try:
                        lines = read_lines(ctx, s.file_path)
                        src = numbered(lines[s.line_start - 1:span], s.line_start)
                    except ToolError:
                        src = ""
                    results.append({"symbol": s.qualified_name, "kind": s.kind, "file": s.file_path,
                                    "start_line": s.line_start, "end_line": s.line_end, "context": src})
                    ctx.note(ctx.files_read, s.file_path)
        return {"name": args.name, "definitions": results[:20]}


class FindReferencesInput(BaseModel):
    name: str = Field(min_length=2, max_length=200, description="Identifier to find, matched as a whole word")
    max_results: int = Field(30, ge=1, le=60)


class FindReferences(Tool):
    name = "find_references"
    description = ("Find where an identifier is used: a case-sensitive, whole-word text search over Python files, with "
                   "definitions flagged. It matches text, not types, so comments, strings and unrelated names that are "
                   "spelled the same also appear, and a very common name can be cut off.")
    Input = FindReferencesInput

    def run(self, ctx: ToolContext, args: FindReferencesInput) -> Dict[str, Any]:
        bare = args.name.split(".")[-1]
        definition = re.compile(ctx.language.definition_pattern(bare))
        matches = LexicalSearch(ctx.sandbox.workspace_dir).search(bare, case_sensitive=True, whole_word=True,
                                                                  file_extension=ctx.language.extensions,
                                                                  max_matches=args.max_results + 1)
        refs = [
            {"file": m.file_path, "line": m.line_number, "text": m.line_content[:300],
             "is_definition": bool(definition.match(m.line_content))}
            for m in matches[:args.max_results]
        ]
        return {"name": args.name, "references": refs, "files": sorted({r["file"] for r in refs}),
                "truncated": len(matches) > args.max_results}
