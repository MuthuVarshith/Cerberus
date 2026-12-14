"""Cut evenly spaced still frames from a bug video with ffmpeg."""
from __future__ import annotations

import os
import shutil
import subprocess
from typing import List

VIDEO_EXTENSIONS = (".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v", ".gif")
MAX_VIDEO_BYTES = 200 * 1024 * 1024
MAX_VIDEO_SECONDS = 600.0
DEFAULT_MAX_FRAMES = 12
FRAME_WIDTH = 1024


class VideoError(RuntimeError):
    """The video cannot be used (missing ffmpeg, unsupported file, too large, unreadable)."""


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise VideoError(f"{name} is required for bug videos and was not found. Install ffmpeg "
                         "(Windows: winget install ffmpeg; Ubuntu/WSL: sudo apt install ffmpeg).")
    return path


def check_video(path: str) -> None:
    if not os.path.isfile(path):
        raise VideoError(f"Video not found: {path}")
    if not path.lower().endswith(VIDEO_EXTENSIONS):
        raise VideoError(f"Unsupported video type; use one of {', '.join(VIDEO_EXTENSIONS)}")
    if os.path.getsize(path) > MAX_VIDEO_BYTES:
        raise VideoError(f"Video is larger than {MAX_VIDEO_BYTES // (1024 * 1024)} MB")


def duration_seconds(path: str) -> float:
    proc = subprocess.run(
        [_tool("ffprobe"), "-v", "error", "-protocol_whitelist", "file", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True, timeout=60)
    try:
        value = float(proc.stdout.strip())
    except ValueError:
        raise VideoError(f"Could not read the video's duration: {proc.stderr.strip()[:200]}") from None
    if value <= 0:
        raise VideoError("The video has no duration.")
    if value > MAX_VIDEO_SECONDS:
        raise VideoError(f"Video is longer than {int(MAX_VIDEO_SECONDS)} seconds; trim it to the bug.")
    return value


def frame_rate(duration: float, max_frames: int) -> float:
    """Frames per second that spreads `max_frames` evenly over the whole video."""
    return max(max_frames, 1) / max(duration, 0.1)


def extract_frames(path: str, out_dir: str, max_frames: int = DEFAULT_MAX_FRAMES) -> List[str]:
    """JPEG frames spread over the whole video, at most FRAME_WIDTH pixels wide.

    Only the local file is read (`-protocol_whitelist file`), so a crafted playlist cannot make
    ffmpeg fetch anything over the network.
    """
    check_video(path)
    duration = duration_seconds(path)
    os.makedirs(out_dir, exist_ok=True)
    pattern = os.path.join(out_dir, "frame_%02d.jpg")
    proc = subprocess.run(
        [_tool("ffmpeg"), "-v", "error", "-y", "-protocol_whitelist", "file", "-i", path,
         "-vf", f"fps={frame_rate(duration, max_frames):.5f},scale='min({FRAME_WIDTH},iw)':-2",
         "-frames:v", str(max_frames), "-q:v", "4", pattern],
        capture_output=True, text=True, timeout=180)
    frames = sorted(os.path.join(out_dir, f) for f in os.listdir(out_dir) if f.startswith("frame_") and f.endswith(".jpg"))
    if proc.returncode != 0 or not frames:
        raise VideoError(f"ffmpeg could not extract frames: {proc.stderr.strip()[:300]}")
    return frames
