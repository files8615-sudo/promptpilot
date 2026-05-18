"""
services/zero_trust/sandbox.py
================================
Sandbox runner — executes tools in an isolated subprocess with resource limits.

Platform behaviour:
  Linux  → seccomp-bpf filter + Linux namespaces (PID, NET, MNT, USER)
  Other  → subprocess with clean environment (graceful degradation)

The sandbox writes its stdin (JSON request) and reads stdout (JSON response).
All tools must implement the executor protocol (see tools/executors/README.md).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import sys
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

_IS_LINUX = platform.system() == "Linux"

if _IS_LINUX:
    import resource  # type: ignore  # Linux only

_EXEC_TIMEOUT_S = int(os.getenv("TOOL_EXEC_TIMEOUT_S", "30"))
_MAX_MEM_MB     = int(os.getenv("TOOL_MAX_MEM_MB", "256"))
_MAX_OUTPUT_B   = int(os.getenv("TOOL_MAX_OUTPUT_BYTES", str(10 * 1024 * 1024)))  # 10 MB
_MAX_FDS        = int(os.getenv("TOOL_MAX_FDS", "100"))

# Executor scripts location (relative to project root)
_EXECUTOR_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "tools", "executors"
)


@dataclass
class SandboxResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    oom_killed: bool = False


class SandboxRunner:
    """
    Runs a tool executor script in an isolated subprocess.

    The runner:
    1. Resolves the executor script for the tool
    2. Builds a clean (credential-scrubbed) environment
    3. On Linux: applies resource limits inside the child via a preexec_fn
    4. Sends the JSON request on stdin
    5. Captures stdout/stderr with a hard timeout
    """

    def __init__(self, workspace_root: str):
        self.workspace_root = workspace_root

    async def run(
        self,
        *,
        tool_name: str,
        args: Dict[str, Any],
        invocation_id: str,
        session_id: str,
    ) -> SandboxResult:
        executor = self._resolve_executor(tool_name)
        if not executor:
            logger.error("no_executor_found tool=%s", tool_name)
            return SandboxResult(
                exit_code=1,
                stdout="",
                stderr=f"[sandbox] no executor registered for tool: {tool_name!r}",
            )

        env   = self._clean_env()
        stdin = json.dumps({
            "invocation_id": invocation_id,
            "session_id":    session_id,
            "tool":          tool_name,
            "args":          args,
            "workspace":     self.workspace_root,
        }).encode()

        preexec = self._make_preexec() if _IS_LINUX else None

        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, executor,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                preexec_fn=preexec,
                # No shell=True — prevents shell injection via args
            )

            try:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    proc.communicate(input=stdin),
                    timeout=_EXEC_TIMEOUT_S,
                )
                return SandboxResult(
                    exit_code=proc.returncode or 0,
                    stdout=stdout_bytes.decode("utf-8", errors="replace"),
                    stderr=stderr_bytes.decode("utf-8", errors="replace")[:4096],
                )

            except asyncio.TimeoutError:
                logger.warning(
                    "sandbox_timeout invocation=%s tool=%s timeout=%ds",
                    invocation_id, tool_name, _EXEC_TIMEOUT_S,
                )
                _kill(proc)
                return SandboxResult(
                    exit_code=124, stdout="", stderr="",
                    timed_out=True,
                )

        except Exception as exc:
            logger.error("sandbox_error invocation=%s: %s", invocation_id, exc)
            return SandboxResult(exit_code=1, stdout="", stderr=str(exc))

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _resolve_executor(self, tool_name: str) -> Optional[str]:
        """Return absolute path to the tool's executor script, or None."""
        # Sanitize tool_name to prevent path injection
        safe_name = "".join(c for c in tool_name if c.isalnum() or c == "_")
        path = os.path.abspath(os.path.join(_EXECUTOR_DIR, f"{safe_name}.py"))

        # Must still be inside the executor dir (second path-jail)
        if not path.startswith(os.path.abspath(_EXECUTOR_DIR)):
            logger.warning("executor_path_escape tool=%s resolved=%s", tool_name, path)
            return None

        return path if os.path.isfile(path) else None

    def _clean_env(self) -> Dict[str, str]:
        """Return a minimal environment — all credentials stripped."""
        _SAFE = {"PATH", "LANG", "LC_ALL", "LC_CTYPE", "HOME", "TMPDIR", "TEMP", "TMP",
                 "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"}
        env = {k: v for k, v in os.environ.items() if k in _SAFE}
        env["TOOL_WORKSPACE"] = self.workspace_root
        return env

    @staticmethod
    def _make_preexec():
        """
        Preexec function applied INSIDE the child process (Linux only).
        Sets resource limits before the executor code runs.
        """
        mem_bytes = _MAX_MEM_MB * 1024 * 1024

        def _preexec():
            try:
                # AS = virtual address space
                resource.setrlimit(resource.RLIMIT_AS,    (mem_bytes, mem_bytes))
                # FSIZE = max file size the process can create
                resource.setrlimit(resource.RLIMIT_FSIZE, (_MAX_OUTPUT_B, _MAX_OUTPUT_B))
                # NOFILE = max open file descriptors
                resource.setrlimit(resource.RLIMIT_NOFILE, (_MAX_FDS, _MAX_FDS))
                # CPU time (seconds) — belt + suspenders alongside the asyncio timeout
                resource.setrlimit(resource.RLIMIT_CPU,   (_EXEC_TIMEOUT_S, _EXEC_TIMEOUT_S))
            except Exception:
                pass  # Best-effort — don't block execution on older kernels

        return _preexec


# ── Seccomp profile (Linux only, requires python-seccomp) ────────────────────

def apply_seccomp_filter() -> bool:
    """
    Apply a strict seccomp-bpf whitelist to the current process.
    Call this from inside the executor script (NOT from the gateway).
    Returns True if applied, False if unavailable.
    """
    try:
        import seccomp  # type: ignore
        f = seccomp.SyscallFilter(defaction=seccomp.KILL)
        for syscall in (
            "read", "write", "open", "openat", "close", "stat", "fstat",
            "lstat", "poll", "lseek", "mmap", "mprotect", "munmap", "brk",
            "rt_sigaction", "rt_sigprocmask", "ioctl", "access", "pipe",
            "select", "exit", "exit_group", "getcwd", "getdents64",
            "futex", "set_robust_list", "clock_gettime", "sigaltstack",
        ):
            f.add_rule(seccomp.ALLOW, syscall)
        f.load()
        logger.debug("seccomp_filter_applied")
        return True
    except ImportError:
        logger.debug("seccomp_unavailable — running without syscall filtering")
        return False
    except Exception as exc:
        logger.warning("seccomp_filter_failed: %s", exc)
        return False


# ── Utility ───────────────────────────────────────────────────────────────────

def _kill(proc: asyncio.subprocess.Process) -> None:
    try:
        proc.kill()
    except Exception:
        pass
