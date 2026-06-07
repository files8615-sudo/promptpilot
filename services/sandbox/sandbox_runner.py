from __future__ import annotations

import os
import tempfile
import shutil
import subprocess
import uuid
from typing import Tuple

SANDBOX_ENABLED = os.getenv("SANDBOX_ENABLED", "false").lower() in ("1", "true", "yes")
SANDBOX_ROOT = os.getenv("SANDBOX_ROOT") or None


class SandboxError(RuntimeError):
    pass


def _sandbox_workdir() -> str:
    base = SANDBOX_ROOT or tempfile.gettempdir()
    path = os.path.join(base, "sandbox_runs")
    os.makedirs(path, exist_ok=True)
    return path


def run_code_in_sandbox(code: str, filename: str = "script.py", timeout: int = 10) -> Tuple[int, str, str]:
    """Run a code snippet in a minimal isolated process.

    NOTE: This is an initial, pragmatic stub. For production use, replace with
    a hardened runtime: unprivileged container (gVisor), WASM runtime, or
    OS-level sandboxing (seccomp + user namespacing).
    """
    raise SandboxError(
        "Sandbox execution is disabled due to critical security risks (RCE/LPE). "
        "The current implementation uses host subprocesses with no isolation. "
        "A secure container runtime (e.g. gVisor, Firecracker, or WASM) must be integrated "
        "before enabling sandbox execution."
    )
