#!/usr/bin/env python3
"""
Phase 0 audit probe of harness/docker_sandbox.py in the real Docker engine (CERBERUS X).

Needs Docker and the image cerberus-sandbox:py3.11. Run from autonomous-pr-fixer/:
    python ../docs/cerberus-x/probes/sandbox_probe.py

Measures, through the real Sandbox class (repair-phase container: --network none, cap-drop ALL):
  1. host-process peak RSS when a command in the container prints OUTPUT_MB of stdout
     (the harness reads all of it before _bound_output truncates to 500 000 chars);
  2. whether a write of DISK_MB to /workspace (bind mount) is bounded, vs the 512 MB /tmp tmpfs;
  3. the uid the container runs as and whether its root filesystem is writable.
Prints facts only; it modifies nothing outside a temporary workspace, which it destroys.
"""
from __future__ import annotations

import os
import resource
import subprocess
import sys
import tempfile

sys.path.insert(0, os.getcwd())
from harness.docker_sandbox import Sandbox  # noqa: E402

OUTPUT_MB = 1000
DISK_MB = 1024


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0  # Linux: KiB


def main() -> int:
    src = tempfile.mkdtemp(prefix="probe_src_")
    subprocess.run(["git", "init", "-q", src], check=True)
    subprocess.run(["git", "-C", src, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q",
                    "--allow-empty", "-m", "init"], check=True)
    sb = Sandbox(base_dir=src, isolation="docker", timeout_sec=300)
    try:
        r = sb.exec("id -u; touch /usr/local/probe_rootfs && echo rootfs_writable || echo rootfs_readonly")
        print(f"[3] container: {r.stdout.strip().replace(chr(10), ' | ')}")

        before = rss_mb()
        r = sb.exec(f"head -c {OUTPUT_MB * 1000 * 1000} /dev/zero | tr '\\0' a", timeout=300)
        after = rss_mb()
        print(f"[1] printed {OUTPUT_MB} MB to stdout: exit={r.exit_code} kept_chars={len(r.stdout)} "
              f"host peak RSS before={before:.0f} MB after={after:.0f} MB")

        r = sb.exec(f"head -c {DISK_MB}M /dev/zero > /workspace/probe_big && ls -l /workspace/probe_big "
                    f"&& df -h /workspace | tail -1", timeout=300)
        print(f"[2] /workspace write of {DISK_MB} MiB: exit={r.exit_code} :: {r.output.strip()[:300]}")
        host_file = os.path.join(sb.workspace_dir, "probe_big")
        print(f"    on host: {host_file} size={os.path.getsize(host_file) if os.path.exists(host_file) else 'absent'}")
        r = sb.exec(f"head -c {DISK_MB}M /dev/zero > /tmp/probe_big; echo exit=$?; ls -l /tmp/probe_big", timeout=300)
        print(f"[2] /tmp (tmpfs 512m) write of {DISK_MB} MiB: {r.output.strip()[:300]}")
    finally:
        sb.destroy()
        subprocess.run(["rm", "-rf", src])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
