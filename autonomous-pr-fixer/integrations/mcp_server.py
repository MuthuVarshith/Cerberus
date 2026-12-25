"""Cerberus as an MCP server over stdio: another coding agent writes the patch, the Cerberus gate judges it.

    python main.py agent mcp --root /path/to/your/repositories

Newline-delimited JSON-RPC 2.0, tools only, so no SDK dependency is needed. It verifies patches and reads run
records. It cannot publish, approve or merge, it always uses the default sandbox, and it only accepts
repositories inside --root.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import uuid
from typing import Any, Callable, Dict, List, Optional, TextIO, Tuple, Type

from pydantic import BaseModel, Field, ValidationError

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


class ToolInputError(ValueError):
    """Shown to the client as a tool error."""


class VerifyPatchInput(BaseModel):
    repo_dir: str = Field(description="Git repository, absolute or relative to the server's --root")
    issue_title: str = Field(min_length=1, max_length=300)
    issue_body: str = Field("", max_length=60_000, description="Bug description; Cerberus localizes the allowed file from it")
    reproduction_test: str = Field(min_length=1, max_length=60_000,
                                   description="Test file that fails on the base commit because of the bug (pytest, or the project's own "
                                               "JavaScript/TypeScript test runner)")
    reproduction_path: str = Field("", max_length=300, pattern=r"^[\w@.()\[\]/-]*$",
                                   description="File name or repository path of that test, e.g. test/parse.test.ts; its extension says the language")
    diff: str = Field(min_length=1, max_length=1_000_000, description="Unified diff against the base commit")
    base_ref: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$", description="Base commit (default: HEAD)")


class RunStatsInput(BaseModel):
    pass


class GetRunInput(BaseModel):
    run_id: str = Field(description="Repair run id, e.g. repair_1a2b3c4d5e")


class CerberusMCP:
    def __init__(self, root: str, runs_dir: str, isolation: Optional[str] = None):
        self.root = os.path.realpath(root)
        self.runs_dir = runs_dir
        self.isolation = isolation   # tests only; None is the Docker default
        self.tools: Dict[str, Tuple[str, Type[BaseModel], Callable[[Any], Dict[str, Any]]]] = {
            "verify_patch": (
                "Judge a bug-fix patch with the Cerberus gate. On a fresh copy of the base commit, in a Docker sandbox, "
                "it checks that the reproduction test fails without the patch and passes with it, runs the full test "
                "suite for regressions and checks the change stays in scope. Returns ADMITTED or a refusal with the "
                "stage, code and failing tests. It can take minutes, and it changes nothing in the repository.",
                VerifyPatchInput, self.verify_patch),
            "run_stats": ("Success rate, cost per fix and attempts over the repair runs saved on this machine.",
                          RunStatsInput, self.run_stats),
            "get_run": ("Outcome of one saved repair run: status, attempts, changed files and gate verdicts.",
                        GetRunInput, self.get_run),
        }

    # ------------------------------------------------------------- tools

    def _repo(self, repo_dir: str) -> str:
        path = os.path.realpath(os.path.join(self.root, repo_dir))
        if path != self.root and not path.startswith(self.root.rstrip(os.sep) + os.sep):
            raise ToolInputError("repo_dir is outside the directory this server was started for.")
        if not os.path.exists(os.path.join(path, ".git")):
            raise ToolInputError("repo_dir is not the top of a Git repository.")
        return path

    def verify_patch(self, args: VerifyPatchInput) -> Dict[str, Any]:
        from repair.verification.adapter import CerberusGate

        run_id = f"mcp_{uuid.uuid4().hex[:10]}"
        gate = CerberusGate(repo_dir=self._repo(args.repo_dir), issue_number=1, issue_title=args.issue_title,
                            issue_body=args.issue_body or args.issue_title, reproduction_test=args.reproduction_test,
                            base_ref=args.base_ref, artifacts_dir=os.path.join(self.runs_dir, run_id, "gate"),
                            isolation=self.isolation, reproduction_name=args.reproduction_path)
        fb = gate.verify(args.diff, 1, run_id=run_id)
        return {**fb.for_model(), "run_json": fb.run_json_path}

    def run_stats(self, args: RunStatsInput) -> Dict[str, Any]:
        from repair.metrics.run_stats import run_stats

        return run_stats(self.runs_dir)

    def get_run(self, args: GetRunInput) -> Dict[str, Any]:
        from repair.state import RepairState

        if not RUN_ID.match(args.run_id):
            raise ToolInputError("That is not a run id.")
        try:
            with open(os.path.join(self.runs_dir, args.run_id, "agent_run.json"), encoding="utf-8") as f:
                state = RepairState.model_validate_json(f.read())
        except (OSError, ValueError):
            raise ToolInputError(f"No readable record for run {args.run_id}.") from None
        return {"run_id": state.run_id, "issue": f"{state.issue_id} {state.issue_title}",
                "final_status": state.final_status.value if state.final_status else None, "message": state.final_message,
                "model": state.model, "attempts": [{"files": a.changed_files, "verdict": a.feedback.status.value,
                                                    "failure_code": a.feedback.failure_code} for a in state.attempts],
                "tool_calls": len(state.tool_calls), "total_tokens": state.total_tokens,
                "estimated_cost": state.estimated_cost, "duration_seconds": state.duration_seconds}

    # ---------------------------------------------------------- protocol

    def _specs(self) -> List[Dict[str, Any]]:
        return [{"name": name, "description": text, "inputSchema": model.model_json_schema()}
                for name, (text, model, _fn) in self.tools.items()]

    def _call_tool(self, params: Dict[str, Any]) -> Dict[str, Any]:
        _text, model, fn = self.tools[params["name"]]
        try:
            with contextlib.redirect_stdout(sys.stderr):   # stdout carries the protocol
                payload = fn(model.model_validate(params.get("arguments") or {}))
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
            return {"content": [{"type": "text", "text": f"Invalid arguments: {problems}"}], "isError": True}
        except ToolInputError as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
        except Exception as exc:
            return {"content": [{"type": "text", "text": f"{type(exc).__name__}: {str(exc)[:300]}"}], "isError": True}
        return {"content": [{"type": "text", "text": json.dumps(payload, default=str)}], "isError": False}

    def handle(self, msg: Any) -> Optional[Dict[str, Any]]:
        """The response to one JSON-RPC message, or None for a notification."""
        if not isinstance(msg, dict) or not isinstance(msg.get("method"), str):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
        if "id" not in msg:
            return None
        method = msg["method"]
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        reply: Dict[str, Any] = {"jsonrpc": "2.0", "id": msg["id"]}
        if method == "initialize":
            asked = params.get("protocolVersion")
            reply["result"] = {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                               "capabilities": {"tools": {}}, "serverInfo": {"name": "cerberus", "version": "1.0"}}
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            reply["result"] = {"tools": self._specs()}
        elif method == "tools/call" and params.get("name") in self.tools:
            reply["result"] = self._call_tool(params)
        elif method == "tools/call":
            reply["error"] = {"code": -32602, "message": "Unknown tool"}
        else:
            reply["error"] = {"code": -32601, "message": f"Method not found: {method}"[:200]}
        return reply


def serve(server: CerberusMCP, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None) -> None:
    source, sink = stdin or sys.stdin, stdout or sys.stdout
    for line in source:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply: Optional[Dict[str, Any]] = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            reply = server.handle(msg)
        if reply is not None:
            sink.write(json.dumps(reply) + "\n")
            sink.flush()
