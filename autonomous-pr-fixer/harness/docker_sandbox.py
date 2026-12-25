"""
Execution sandbox for repository code.

Principle: untrusted repository code never runs with the host's credentials.

Isolation modes:
  - ``docker`` (default): commands run in a container with no network, dropped
    capabilities, no-new-privileges, memory/CPU/PID limits, a tmpfs /tmp, an
    in-container kill timeout, and an environment containing no host variables.
    Dependency installation, which needs network, runs first in a separate
    networked setup container whose filesystem is committed to an image; the
    repair container then starts from that image with networking disabled.
    If Docker or the sandbox image is unavailable, construction fails. There is
    no fallback.
  - ``host-unsafe``: commands run on the host as the current user. It must be
    requested explicitly, prints a warning, passes only an allowlisted set of
    environment variables (no tokens or API keys), and does not run dependency
    installation. It is for trusted local fixtures and tests only; the pipeline
    never publishes from it.

Workspaces are fresh clones of the source repository's HEAD commit, so
uncommitted changes in the source are never part of what is verified.

The host never follows a symlink inside the workspace. Repository content and
code running in the container can create symlinks there, and on Linux and macOS
hosts the bind mount exposes them as real symlinks: following one would let a
harness read or write land outside the workspace. Host-side file access goes
through `_safe_resolve`, which refuses any symlinked path component, and no
container process outlives the command that started it, so nothing can swap a
path while the host is using it.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from harness.py_interpreter import CONTAINER_PYTHON, HOST_PYTHON

MAX_OUTPUT_CHARS = 500_000

ISOLATION_DOCKER = "docker"
ISOLATION_HOST_UNSAFE = "host-unsafe"
ISOLATION_MODES = (ISOLATION_DOCKER, ISOLATION_HOST_UNSAFE)

DEFAULT_IMAGE = "cerberus-sandbox:py3.11"
HARNESS_DIR = ".cerberus"

CONTAINER_WORKDIR = "/workspace"

#: A container whose host process was killed (a worker timeout, a hard interrupt) is
#: never destroyed by it; PID 1 exits after this long and `--rm` removes it.
DEFAULT_MAX_LIFETIME_SECONDS = 4 * 60 * 60
CONTAINER_LABEL = "cerberus.sandbox=true"

#: PID 1 of every container: reaps orphaned processes, so processes killed after a
#: command do not linger as zombies that count against the PID limit, and exits
#: (stopping the container) once the lifetime in argv[1] has passed.
_REAPER = (
    "import os, sys, time\n"
    "deadline = time.monotonic() + float(sys.argv[1])\n"
    "while time.monotonic() < deadline:\n"
    "    try:\n"
    "        pid, _ = os.waitpid(-1, os.WNOHANG)\n"
    "    except ChildProcessError:\n"
    "        pid = 0\n"
    "    if not pid:\n"
    "        time.sleep(0.5)\n"
)

#: Runs one command under an in-container kill timer, then kills every process the
#: command left behind (kill -1 spares PID 1 and the calling shell).
_EXEC_WRAPPER = 'umask 0000; timeout -s KILL "$1" sh -c "$2"; rc=$?; kill -9 -1 2>/dev/null; exit $rc'

#: Host variables passed through in host-unsafe mode. Everything else, including
#: GITHUB_TOKEN and model API keys, is dropped.
HOST_ENV_ALLOWLIST = (
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR",
    "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "LANG", "LC_ALL", "LC_CTYPE",
    "USER", "USERNAME", "SHELL", "TERM",
)
_SECRET_MARKERS = ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "APIKEY", "CREDENTIAL", "PRIVATE_KEY")


class SandboxError(RuntimeError):
    """The sandbox cannot provide the isolation or workspace a run requires."""


class SandboxUnavailableError(SandboxError):
    """Safe isolation is not available on this machine."""


class WorkspaceError(SandboxError):
    """The source repository cannot be turned into a verifiable workspace."""


def _bound_output(text: Optional[str]) -> str:
    """Bound output to MAX_OUTPUT_CHARS to prevent memory exhaustion."""
    if text is None:
        return ""
    if len(text) > MAX_OUTPUT_CHARS:
        return text[:MAX_OUTPUT_CHARS] + "\n[... output truncated at 500KB to prevent memory exhaustion ...]"
    return text


#: Bytes kept per stream by _run_capped: enough for MAX_OUTPUT_CHARS characters of UTF-8.
_CAPTURE_LIMIT_BYTES = MAX_OUTPUT_CHARS * 4


def _run_capped(argv: Sequence[str], timeout: int, limit: int = _CAPTURE_LIMIT_BYTES) -> subprocess.CompletedProcess:
    """subprocess.run(capture_output=True, text=True) that keeps at most `limit` bytes per stream.

    The rest is read and discarded, so the child never blocks on a full pipe. Raises
    subprocess.TimeoutExpired after killing the child, like subprocess.run.
    """
    import threading

    proc = subprocess.Popen(list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    kept: Dict[str, List[bytes]] = {"out": [], "err": []}

    def drain(stream: Any, key: str) -> None:
        size = 0
        for chunk in iter(lambda: stream.read(65536), b""):
            if size < limit:
                kept[key].append(chunk[: limit - size])
            size += len(chunk)
        stream.close()

    readers = [threading.Thread(target=drain, args=(proc.stdout, "out"), daemon=True),
               threading.Thread(target=drain, args=(proc.stderr, "err"), daemon=True)]
    for t in readers:
        t.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        for t in readers:
            t.join(timeout=5)
        raise
    for t in readers:
        t.join()

    def text(key: str) -> str:
        # Same newline translation as subprocess.run(text=True) (universal newlines).
        return b"".join(kept[key]).decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")

    return subprocess.CompletedProcess(list(argv), proc.returncode, text("out"), text("err"))


def _kill_process_tree(pid: int) -> None:
    """Terminates a process and all its children across OS platforms."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        else:
            import signal
            os.killpg(os.getpgid(pid), signal.SIGKILL)
    except Exception:
        pass


def _remove_tree(path: str) -> None:
    """Delete a directory tree, including read-only files git creates on Windows."""
    def _retry(func, target, *_):
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_retry)
    else:
        shutil.rmtree(path, onerror=_retry)


def resolve_isolation(explicit: Optional[str] = None) -> str:
    """Explicit argument, then CERBERUS_SANDBOX, then Docker."""
    mode = (explicit or os.environ.get("CERBERUS_SANDBOX", "") or ISOLATION_DOCKER).strip().lower()
    if mode not in ISOLATION_MODES:
        raise SandboxError(f"Unknown sandbox isolation mode {mode!r}; expected one of {ISOLATION_MODES}.")
    return mode


def _resolve_lifetime(explicit: Optional[int]) -> int:
    """Explicit argument, then CERBERUS_SANDBOX_MAX_LIFETIME_SECONDS, then the default."""
    raw = explicit if explicit is not None else os.environ.get("CERBERUS_SANDBOX_MAX_LIFETIME_SECONDS", "")
    if raw == "":
        return DEFAULT_MAX_LIFETIME_SECONDS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        raise SandboxError(f"Invalid sandbox lifetime {raw!r}; expected a positive number of seconds.")
    return value


def host_unsafe_environment(source: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Environment for host-unsafe commands: allowlisted, and never a secret."""
    source = os.environ if source is None else source
    upper = {k.upper(): k for k in source}
    env: Dict[str, str] = {}
    for name in HOST_ENV_ALLOWLIST:
        key = upper.get(name)
        if key is None:
            continue
        if any(marker in name for marker in _SECRET_MARKERS):
            continue
        env[key] = source[key]
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


@dataclass
class ExecResult:
    exit_code: int
    stdout: str
    stderr: str
    duration_sec: float
    timed_out: bool = False

    @property
    def output(self) -> str:
        combined = []
        if self.stdout:
            combined.append(self.stdout)
        if self.stderr:
            combined.append(self.stderr)
        return "\n".join(combined).strip()


def _run_host_git(args: Sequence[str], cwd: Optional[str] = None, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=host_unsafe_environment(),
    )


class Sandbox:
    """A cloned workspace plus an isolated place to run commands against it."""

    def __init__(
        self,
        base_dir: Optional[str] = None,
        image: Optional[str] = None,
        timeout_sec: int = 60,
        isolation: Optional[str] = None,
        memory: str = "2g",
        cpus: str = "2",
        pids_limit: int = 256,
        base_ref: Optional[str] = None,
        max_lifetime_sec: Optional[int] = None,
    ):
        self.isolation = resolve_isolation(isolation)
        self.max_lifetime_sec = _resolve_lifetime(max_lifetime_sec)
        self.image = image or os.environ.get("CERBERUS_SANDBOX_IMAGE", "") or DEFAULT_IMAGE
        self._image_given = bool(image)
        self.language: Any = None  # a harness.languages pack; None means Python
        self.reproduction_test_path: Optional[str] = None  # None: the language's usual place
        self.timeout_sec = timeout_sec
        self.memory = memory
        self.cpus = cpus
        self.pids_limit = pids_limit
        self.is_alive = False
        self.container_id: Optional[str] = None
        self.setup_image: Optional[str] = None
        self.setup_skipped = False
        self.base_commit: Optional[str] = None
        self.source_dirty = False
        self._repair_started = False
        self._run_id = uuid.uuid4().hex[:12]

        if self.is_docker:
            self._require_docker()
        else:
            print(
                "[UNSAFE] host-unsafe sandbox: repository code runs on this machine as the current user, "
                "without container isolation. Use only for trusted local fixtures.",
                file=sys.stderr,
            )

        # The workspace is a subdirectory of a private (0700) temp root so that it
        # can be made world-writable for the container user on POSIX hosts
        # without exposing it to other local users.
        self._root_dir = tempfile.mkdtemp(prefix="cerberus_ws_")
        self.workspace_dir = os.path.join(self._root_dir, "ws")
        try:
            if base_dir is not None:
                self._clone_source(base_dir, base_ref)
            else:
                os.makedirs(self.workspace_dir)
        except Exception:
            _remove_tree(self._root_dir)
            raise
        self.is_alive = True

    # ------------------------------------------------------------------ setup

    @property
    def is_docker(self) -> bool:
        return self.isolation == ISOLATION_DOCKER

    @property
    def python_cmd(self) -> str:
        """Interpreter token valid for commands executed inside this sandbox."""
        return CONTAINER_PYTHON if self.is_docker else HOST_PYTHON

    def _clone_source(self, base_dir: str, base_ref: Optional[str] = None) -> None:
        if not os.path.isdir(base_dir):
            raise WorkspaceError(f"Repository path does not exist: {base_dir}")
        ref = base_ref or "HEAD"
        if ref.startswith("-"):
            raise WorkspaceError(f"Invalid base revision {ref!r}.")
        head = _run_host_git(["rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"], cwd=base_dir)
        if head.returncode != 0:
            if base_ref:
                raise WorkspaceError(f"Base revision {base_ref!r} does not name a commit in {base_dir}.")
            raise WorkspaceError(
                f"{base_dir} is not a git repository with at least one commit; "
                "there is no base revision to verify against."
            )
        self.base_commit = head.stdout.strip()
        status = _run_host_git(["status", "--porcelain"], cwd=base_dir)
        self.source_dirty = base_ref is None and bool(status.stdout.strip())

        # core.autocrlf=false before checkout: host git and container git must see
        # identical bytes, or every line reads as modified.
        clone = _run_host_git(
            ["clone", "--quiet", "--no-checkout", "--no-hardlinks", "-c", "core.autocrlf=false",
             os.path.abspath(base_dir), self.workspace_dir],
            timeout=600,
        )
        if clone.returncode != 0:
            raise WorkspaceError(f"git clone failed: {clone.stderr.strip()}")
        if _run_host_git(["cat-file", "-e", f"{self.base_commit}^{{commit}}"], cwd=self.workspace_dir).returncode != 0:
            fetch = _run_host_git(["fetch", "--quiet", os.path.abspath(base_dir), self.base_commit], cwd=self.workspace_dir)
            if fetch.returncode != 0:
                raise WorkspaceError(f"Could not fetch base commit {self.base_commit}: {fetch.stderr.strip()}")
        checkout = _run_host_git(["checkout", "--quiet", "--detach", self.base_commit], cwd=self.workspace_dir)
        if checkout.returncode != 0:
            raise WorkspaceError(f"git checkout of {self.base_commit} failed: {checkout.stderr.strip()}")
        _run_host_git(["config", "user.name", "Cerberus"], cwd=self.workspace_dir)
        _run_host_git(["config", "user.email", "cerberus@localhost"], cwd=self.workspace_dir)
        self.ensure_harness_dir()
        self._exclude_from_git([f"/{HARNESS_DIR}/"])

    def _exclude_from_git(self, patterns: Sequence[str]) -> None:
        """Only before any repository code runs; afterwards .git is untrusted."""
        exclude = self._safe_resolve(os.path.join(".git", "info", "exclude"))
        os.makedirs(os.path.dirname(exclude), exist_ok=True)
        with open(exclude, "a", encoding="utf-8") as f:
            f.write("\n" + "".join(f"{p}\n" for p in patterns))

    def ensure_harness_dir(self) -> str:
        """Create `.cerberus/` for harness files.

        Files written there (reproduction tests, JUnit reports) never appear in a
        diff (the clone's .git/info/exclude hides the directory), are never
        collected by a normal pytest run (hidden directory), and are never committed.
        """
        path = self._safe_resolve(HARNESS_DIR)
        if os.path.lexists(path) and not os.path.isdir(path):
            raise WorkspaceError(f"{HARNESS_DIR} in the workspace is not a directory.")
        os.makedirs(path, exist_ok=True)
        return path

    def run_setup(self, commands: Sequence[str], timeout: Optional[int] = None) -> List[ExecResult]:
        """Run dependency installation in a networked phase, before any repair command.

        Docker: a setup container with network access runs the commands; its
        filesystem is committed to an image, and later commands run in a fresh
        container from that image with networking disabled.
        Host-unsafe: installation is skipped, so nothing is installed into the
        host interpreter; `setup_skipped` records that.
        """
        if not self.is_alive:
            raise SandboxError("Sandbox is not active or has been destroyed.")
        if self._repair_started:
            raise SandboxError("Setup must run before any repair-phase command.")
        if not commands:
            return []
        if not self.is_docker:
            self.setup_skipped = True
            print(
                "[UNSAFE] host-unsafe sandbox: skipping dependency installation "
                f"({len(commands)} command(s)) to avoid modifying the host interpreter.",
                file=sys.stderr,
            )
            return []

        effective_timeout = timeout or self.timeout_sec
        self._prepare_mount()
        setup_container = self._start_container(self.image, network="bridge")
        results: List[ExecResult] = []
        try:
            for cmd in commands:
                res = self._docker_exec(setup_container, cmd, effective_timeout)
                results.append(res)
                if res.exit_code != 0:
                    return results
            image_tag = f"cerberus-setup-{self._run_id}"
            commit = self._docker(["commit", setup_container, image_tag], timeout=300)
            if commit.returncode != 0:
                raise SandboxError(f"docker commit failed: {commit.stderr.strip()}")
            self.setup_image = image_tag
            return results
        finally:
            self._docker(["rm", "-f", setup_container], timeout=60)

    # --------------------------------------------------------------- docker

    def _docker(self, args: Sequence[str], timeout: int = 60) -> subprocess.CompletedProcess:
        """Single choke point for Docker CLI calls (and for tests to intercept).

        Output is capped while it is read (_run_capped), so a command that prints gigabytes inside
        the container cannot exhaust the host's memory; exec output is cut to MAX_OUTPUT_CHARS later.
        """
        return _run_capped(["docker", *args], timeout=timeout)

    def _require_docker(self) -> None:
        if shutil.which("docker") is None:
            raise SandboxUnavailableError(
                "Docker is required for sandboxed execution and was not found. Install Docker, or pass "
                "--unsafe-local-sandbox for trusted local fixtures only."
            )
        try:
            info = self._docker(["info"], timeout=15)
        except Exception as exc:
            raise SandboxUnavailableError(f"Docker is installed but not usable: {exc}") from exc
        if info.returncode != 0:
            raise SandboxUnavailableError(f"Docker daemon is not reachable: {info.stderr.strip()[:300]}")
        self._require_image(self.image, "Dockerfile")

    def _require_image(self, image: str, dockerfile: str) -> None:
        inspect = self._docker(["image", "inspect", image], timeout=30)
        if inspect.returncode != 0:
            chosen = "" if dockerfile == "Dockerfile" else f"-f sandbox/{dockerfile} "
            raise SandboxUnavailableError(
                f"Sandbox image {image!r} is not available. Build it with: "
                f"docker build -t {image} {chosen}sandbox/"
            )

    def use_language(self, pack: Any) -> None:
        """Switch a fresh workspace to another language's image and hide what its tools write from git."""
        if self._repair_started or self.setup_image:
            raise SandboxError("The language must be chosen before anything runs in the sandbox.")
        if self.is_docker and not self._image_given:
            image = os.environ.get(f"CERBERUS_SANDBOX_IMAGE_{pack.name.upper()}", "") or pack.image
            self._require_image(image, pack.dockerfile)
            self.image = image
        self._exclude_from_git(pack.excluded_paths())
        self.language = pack

    def container_args(self, image: str, network: str, name: str) -> List[str]:
        """`docker run` arguments for a sandbox container."""
        return [
            "run", "-d", "--rm",
            "--name", name,
            "--label", CONTAINER_LABEL,
            "--network", network,
            "--memory", self.memory,
            "--memory-swap", self.memory,
            "--cpus", self.cpus,
            "--pids-limit", str(self.pids_limit),
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true",
            "--tmpfs", "/tmp:rw,size=512m",
            "-e", "HOME=/tmp",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", "PYTHONUNBUFFERED=1",
            "-e", "GIT_TERMINAL_PROMPT=0",
            "-v", f"{os.path.abspath(self.workspace_dir)}:{CONTAINER_WORKDIR}",
            "-w", CONTAINER_WORKDIR,
            image,
            CONTAINER_PYTHON, "-c", _REAPER, str(self.max_lifetime_sec),
        ]

    def _prepare_mount(self) -> None:
        if os.name != "nt":
            # Container root has no CAP_DAC_OVERRIDE, so it can only write where
            # "other" may. The private temp root keeps this from other host users.
            # What setup installed belongs to the container user already, and only an owner can chmod.
            me = os.geteuid()
            for dirpath, dirnames, filenames in os.walk(self.workspace_dir):
                if me == 0 or os.stat(dirpath).st_uid == me:
                    os.chmod(dirpath, 0o777)
                for fn in filenames:
                    full = os.path.join(dirpath, fn)
                    if not os.path.islink(full) and (me == 0 or os.stat(full).st_uid == me):
                        os.chmod(full, os.stat(full).st_mode | 0o666)

    def _start_container(self, image: str, network: str) -> str:
        name = f"cerberus-{self._run_id}-{network}"
        res = self._docker(self.container_args(image, network, name), timeout=120)
        if res.returncode != 0 or not res.stdout.strip():
            raise SandboxUnavailableError(f"docker run failed: {res.stderr.strip()[:500]}")
        return res.stdout.strip()[:12]

    def _ensure_repair_container(self) -> str:
        if self.container_id is None:
            self._prepare_mount()
            self.container_id = self._start_container(self.setup_image or self.image, network="none")
        self._repair_started = True
        return self.container_id

    def _docker_exec(self, container: str, cmd: str, timeout: int) -> ExecResult:
        start = time.time()
        # The kill timer runs inside the container: timing out the docker CLI on
        # the host would leave the process running in the container. The command
        # is passed as a positional argument, never interpolated into the wrapper.
        args = [
            "exec", "-w", CONTAINER_WORKDIR, container,
            "sh", "-c", _EXEC_WRAPPER, "sh", str(int(timeout)), cmd,
        ]
        try:
            proc = self._docker(args, timeout=int(timeout) + 30)
        except subprocess.TimeoutExpired:
            return ExecResult(124, "", f"Timed out after {timeout}s.", time.time() - start, timed_out=True)
        duration = time.time() - start
        timed_out = proc.returncode == 137 and duration >= timeout - 1
        return ExecResult(
            exit_code=124 if timed_out else proc.returncode,
            stdout=_bound_output(proc.stdout),
            stderr=_bound_output(proc.stderr) + (f"\nTimed out after {timeout}s." if timed_out else ""),
            duration_sec=duration,
            timed_out=timed_out,
        )

    # ------------------------------------------------------------- commands

    def _safe_resolve(self, rel_path: str, allow_final_symlink: bool = False) -> str:
        """Host path for a workspace file: no traversal, and no symlinked component.

        `allow_final_symlink` is only for unlinking, which removes a link without
        following it.
        """
        abs_workspace = os.path.abspath(self.workspace_dir)
        target = os.path.abspath(os.path.join(self.workspace_dir, rel_path))
        if os.path.commonpath([abs_workspace, target]) != abs_workspace or target == abs_workspace:
            raise ValueError(f"Path traversal detected: '{rel_path}' escapes sandbox workspace.")
        parts = os.path.relpath(target, abs_workspace).split(os.sep)
        current = abs_workspace
        for index, part in enumerate(parts):
            current = os.path.join(current, part)
            if os.path.islink(current) and not (allow_final_symlink and index == len(parts) - 1):
                raise WorkspaceError(f"Refusing to follow a symlink in the workspace: {rel_path}")
        return target

    def read_bytes(self, rel_path: str, max_bytes: Optional[int] = None) -> bytes:
        """Read a workspace file without following symlinks. FileNotFoundError if absent."""
        target = self._safe_resolve(rel_path)
        fd = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as f:
            return f.read() if max_bytes is None else f.read(max_bytes)

    def remove_file(self, rel_path: str) -> None:
        """Remove a workspace file (or a symlink itself) if present."""
        target = self._safe_resolve(rel_path, allow_final_symlink=True)
        if os.path.lexists(target):
            os.unlink(target)

    def exec(self, cmd: str, timeout: Optional[int] = None) -> ExecResult:
        """Execute a shell command against the workspace under the sandbox's isolation."""
        if not self.is_alive:
            raise RuntimeError("Sandbox is not active or has been destroyed.")
        effective_timeout = timeout or self.timeout_sec
        if self.is_docker:
            return self._docker_exec(self._ensure_repair_container(), cmd, effective_timeout)
        self._repair_started = True
        return self._host_exec(cmd, effective_timeout)

    def _host_exec(self, cmd: str, timeout: int) -> ExecResult:
        start_time = time.time()
        proc = None
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=self.workspace_dir,
                shell=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=host_unsafe_environment(),
                start_new_session=(os.name != "nt"),
            )
            stdout, stderr = proc.communicate(timeout=timeout)
            return ExecResult(
                exit_code=proc.returncode,
                stdout=_bound_output(stdout),
                stderr=_bound_output(stderr),
                duration_sec=time.time() - start_time,
            )
        except subprocess.TimeoutExpired:
            if proc is not None:
                _kill_process_tree(proc.pid)
            return ExecResult(
                exit_code=124,
                stdout="",
                stderr=f"Timed out after {timeout}s.",
                duration_sec=time.time() - start_time,
                timed_out=True,
            )

    def write_file(self, rel_path: str, content: str) -> None:
        self.write_bytes(rel_path, content.encode("utf-8"))

    def write_bytes(self, rel_path: str, data: bytes) -> None:
        """Write a workspace file without following symlinks."""
        target = self._safe_resolve(rel_path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(target, flags, 0o666)
        with os.fdopen(fd, "wb") as f:
            f.write(data)

    def read_file(self, rel_path: str) -> str:
        try:
            data = self.read_bytes(rel_path)
        except FileNotFoundError:
            raise FileNotFoundError(f"{rel_path} does not exist in sandbox.") from None
        return data.decode("utf-8", errors="replace")

    def destroy(self) -> None:
        if not self.is_alive:
            return
        if self.is_docker:
            if self.container_id:
                try:
                    self._docker(["rm", "-f", self.container_id], timeout=60)
                except Exception:
                    pass
                self.container_id = None
            if self.setup_image:
                try:
                    self._docker(["rmi", "-f", self.setup_image], timeout=120)
                except Exception:
                    pass
        if os.path.exists(self._root_dir):
            _remove_tree(self._root_dir)
        self.is_alive = False

    def __enter__(self) -> "Sandbox":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.destroy()
