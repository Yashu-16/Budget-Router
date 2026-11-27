"""Isolated execution of model-generated code for HumanEval grading.

mode="docker" (default, preferred): a throwaway python:3.12-slim container with
  --network none, 512 MB memory, 1 CPU, 64 pids, read-only root FS, no privileges.
  The program is piped in on stdin, so nothing on the host is mounted.
mode="local": a subprocess in a temp dir with a 10 s timeout and, on Linux/macOS,
  CPU and memory rlimits. It has NO network isolation; use only if you accept that.

This runs on the developer's machine only. The router server never executes code.
"""

from __future__ import annotations

import os
import shutil
import subprocess  # noqa: S404 - this module's purpose
import sys
import tempfile
from typing import Any

TIMEOUT_S = 10
IMAGE = "python:3.12-slim"


def docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=20).returncode == 0  # noqa: S603,S607
    except (OSError, subprocess.TimeoutExpired):
        return False


def _limits() -> None:  # pragma: no cover - POSIX only
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT_S, TIMEOUT_S))
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))


def run_program(program: str, *, mode: str = "docker") -> tuple[bool, str]:
    kwargs: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="br-sandbox-") as tmp:
        if mode == "docker":
            cmd = [
                "docker", "run", "--rm", "-i", "--network", "none", "--memory", "512m", "--cpus", "1",
                "--pids-limit", "64", "--read-only", "--tmpfs", "/tmp:size=16m",
                "--security-opt", "no-new-privileges", "--user", "65534:65534",
                IMAGE, "timeout", str(TIMEOUT_S), "python", "-I", "-",
            ]
            timeout = TIMEOUT_S + 30  # container start-up overhead
        elif mode == "local":
            cmd = [sys.executable, "-I", "-"]
            kwargs = {"cwd": tmp, "env": {"PATH": os.environ.get("PATH", ""), "PYTHONHASHSEED": "0",
                                          "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}}
            if os.name == "posix":
                kwargs["preexec_fn"] = _limits
            timeout = TIMEOUT_S
        else:
            raise ValueError(f"unknown sandbox mode {mode!r}")
        try:
            proc = subprocess.run(cmd, input=program, capture_output=True, text=True,  # noqa: S603
                                  timeout=timeout, **kwargs)
        except subprocess.TimeoutExpired:
            return False, "timeout"
    if proc.returncode == 0:
        return True, "all tests passed"
    if proc.returncode == 124:
        return False, "timeout"
    tail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or [f"exit {proc.returncode}"]
    return False, tail[0][:300]
