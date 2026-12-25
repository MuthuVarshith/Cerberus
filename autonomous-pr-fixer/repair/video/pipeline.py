"""Bug video -> bug report -> RED-gated reproduction test -> normal Cerberus repair."""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from repair.config import RepairConfig
from repair.video.frames import extract_frames
from repair.video.repro import ReproOutcome, synthesize_reproduction
from repair.video.report import BugReport, describe_frames
from repair.workspace import open_workspace

PLACEHOLDER_TEST = "def test_placeholder():\n    pass\n"
PLACEHOLDER_NAME = "test_reproduce.py"  # the tests written here are Python


@dataclass
class VideoReproduction:
    run_id: str
    out_dir: str
    report: BugReport
    repro: ReproOutcome


def reproduce_from_video(repo_dir: str, video_path: str, config: RepairConfig, note: str = "",
                         base_ref: Optional[str] = None, run_id: Optional[str] = None, out_root: str = "",
                         printer: Optional[Callable[[str], None]] = None) -> VideoReproduction:
    """Steps 1-3: frames, report, reproduction test. Writes everything under out_root/run_id."""
    say = printer or (lambda _line: None)
    run_id = run_id or f"video_{uuid.uuid4().hex[:10]}"
    out_dir = os.path.join(out_root or os.path.join("artifacts", "video"), run_id)
    os.makedirs(out_dir, exist_ok=True)

    say(f"[{run_id}] cutting frames from {os.path.basename(video_path)}")
    frames = extract_frames(video_path, os.path.join(out_dir, "frames"))
    say(f"[{run_id}] {len(frames)} frames; asking the vision model for a bug report")
    report = describe_frames(frames, config, note=note)
    _write_json(os.path.join(out_dir, "bug_report.json"), report.to_dict())
    say(f"[{run_id}] bug report: {report.title}")

    sandbox = open_workspace(repo_dir, PLACEHOLDER_TEST, base_ref=base_ref, isolation=config.isolation,
                             timeout_sec=config.tool_timeout_seconds, test_name=PLACEHOLDER_NAME)
    try:
        repro = synthesize_reproduction(sandbox, report, config, note=note, printer=say)
    finally:
        sandbox.destroy()
    _write_json(os.path.join(out_dir, "reproduction.json"),
                {k: v for k, v in repro.__dict__.items() if k != "transcript"})
    if repro.test_code:
        with open(os.path.join(out_dir, "test_reproduce.py"), "w", encoding="utf-8") as f:
            f.write(repro.test_code)
    say(f"[{run_id}] reproduction: {'accepted by the RED gate' if repro.reproduced else 'not reproduced'}"
        + ("" if repro.reproduced else f" ({repro.message})"))
    return VideoReproduction(run_id, out_dir, report, repro)


def repair_from_video(repo_dir: str, video_path: str, config: RepairConfig, note: str = "",
                      base_ref: Optional[str] = None, run_id: Optional[str] = None, out_root: str = "",
                      printer: Optional[Callable[[str], None]] = None, **repair_options: Any) -> Dict[str, Any]:
    """All four steps. Returns a summary dict; the repair only runs if the bug was reproduced."""
    from repair.runner import RepairTask, run_repair

    vr = reproduce_from_video(repo_dir, video_path, config, note, base_ref, run_id, out_root, printer)
    summary: Dict[str, Any] = {"run_id": vr.run_id, "out_dir": vr.out_dir, "bug_report": vr.report.to_dict(),
                               "reproduced": vr.repro.reproduced, "reproduction_message": vr.repro.message,
                               "final_status": "NOT_REPRODUCED", "admitted": False}
    if vr.repro.reproduced:
        task = RepairTask(repo_dir=os.path.abspath(repo_dir), issue_id=vr.run_id, title=vr.report.title,
                          body=vr.report.as_issue_body(note), reproduction_test=vr.repro.test_code, reproduction_name=PLACEHOLDER_NAME, base_ref=base_ref)
        state = run_repair(task, config, run_id=f"{vr.run_id}-repair", out_root=os.path.join(vr.out_dir, "repair"),
                           printer=printer, **repair_options)
        status = state.final_status.value if state.final_status else "ERROR"
        summary.update(final_status=status, admitted=status == "ADMITTED",
                       patch=state.attempts[-1].diff if state.attempts else "")
    _write_json(os.path.join(vr.out_dir, "summary.json"), summary)
    return summary


def _write_json(path: str, data: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)
