"""The agent's workspace: a Cerberus Sandbox on the base commit, dependencies installed, reproduction test in place.

This reuses the gate's own sandbox and setup detection; there is no second sandbox. In the
default (Docker) isolation, setup is the only networked step and everything the agent runs
afterwards executes offline in the repair container.
"""
from __future__ import annotations

import re
from typing import List, Optional

from agents.repo_setup_agent import RepoSetupAgent
from harness.diff_utils import WorkspaceChanges
from harness.docker_sandbox import Sandbox
from harness.languages import place_reproduction_test, select_language
from harness.repo_config import RepoConfigError, load_repo_config


SCRATCH_SUFFIXES = (".py", ".sh", ".txt", ".log", ".out", ".patch", ".diff", ".orig", ".rej", ".bak")
JS_SCRATCH_SUFFIXES = SCRATCH_SUFFIXES + (".js", ".mjs", ".cjs", ".ts")


class WorkspaceError(RuntimeError):
    pass


def unused_new_files(changes: WorkspaceChanges, language: str = "python") -> List[str]:
    """New files that no line added to another file of the patch names, such as the agent's debug scripts.

    Only file types agents write as scratch count. A module that is found some other way (a plugin
    directory) would be left out wrongly; the gate then refuses the patch, and the agent is told why.
    """
    added = {}
    for section in re.split(r"(?m)^(?=diff --git )", changes.diff_text):
        header = re.search(r"(?m)^\+\+\+ b/(.+?)\t?$", section)
        if header:
            body = section[header.end():]
            added[header.group(1)] = "\n".join(line[1:] for line in body.splitlines() if line.startswith("+"))
    unused = [f for f in changes.new_files if f.endswith(JS_SCRATCH_SUFFIXES if language == "javascript" else SCRATCH_SUFFIXES)]
    kept = [f for f in added if f not in unused]
    for path in kept:  # grows below: a file that a kept file names is kept too
        for f in list(unused):
            name = f.rsplit("/", 1)[-1].split(".")[0]
            if name in ("__init__", "index"):
                name = f.split("/")[-2] if "/" in f else name
            if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", added[path]):
                unused.remove(f)
                kept.append(f)
    return unused


def open_workspace(repo_dir: str, reproduction_test: str, base_ref: Optional[str] = None,
                   isolation: Optional[str] = None, timeout_sec: int = 120, test_name: str = "") -> Sandbox:
    sb = Sandbox(base_dir=repo_dir, isolation=isolation, base_ref=base_ref, timeout_sec=timeout_sec)
    try:
        try:
            cfg = load_repo_config(sb.workspace_dir)
        except RepoConfigError as exc:
            raise WorkspaceError(f".cerberus.yml: {exc}") from None
        select_language(sb, cfg.language, test_name, cfg.test_command)
        plan = RepoSetupAgent(sb).detect()
        commands = cfg.setup if cfg.setup is not None else plan.install_commands
        failed = [r for r in sb.run_setup(commands, timeout=cfg.budgets.command_timeout_seconds) if r.exit_code != 0]
        if failed:
            raise WorkspaceError(f"Dependency installation failed: {failed[0].output[-500:]}")
        sb.ensure_harness_dir()
        sb.write_file(place_reproduction_test(sb, reproduction_test, test_name), reproduction_test)
        return sb
    except BaseException:
        sb.destroy()
        raise
