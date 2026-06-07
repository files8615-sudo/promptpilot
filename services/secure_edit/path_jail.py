"""
PathJail — Directory traversal prevention and banned-path enforcement.

Every target path from an agent MUST pass through PathJail.validate()
before any write, read, or delete is permitted. The jail resolves the
path, verifies it stays inside the declared workspace root, and checks
it against the hard-banned pattern list regardless of user role.
"""
from __future__ import annotations

import logging
from fnmatch import fnmatch
from pathlib import Path
import os

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Patterns that are ALWAYS blocked — no role or scope can override these
# ---------------------------------------------------------------------------
_HARD_BANNED_NAMES = [
    ".env",
    ".env.*",
    "*.key",
    "*.pem",
    "*.p12",
    "*.pfx",
    "*.crt",
    "*.cer",
    "secrets.*",
    "*.secret",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    ".ssh",
    ".aws",
    ".netrc",
]

_HARD_BANNED_DIRS = [
    ".git",
    ".github",
    "__pycache__",
    ".venv",
    ".venv-*",
    "node_modules",
    ".pytest_cache",
    "*.egg-info",
]


class SecurityError(PermissionError):
    """Raised when a path operation violates the workspace security policy."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"[{code}] {message}")


class PathJail:
    """
    Constrains all file-system operations to a declared workspace root.

    Usage::

        jail = PathJail("/home/user/project")
        safe_path = jail.validate("src/api/routes.py")   # OK → Path object
        jail.validate("../../etc/passwd")                 # Raises SecurityError
        jail.validate(".env")                             # Raises SecurityError
    """

    def __init__(self, workspace_root: str):
        self.root: Path = Path(workspace_root).resolve()
        if not self.root.exists():
            raise ValueError(f"Workspace root does not exist: {self.root}")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def validate(self, target: str, *, operation: str = "write") -> Path:
        """
        Validate and canonicalize a target path.

        Args:
            target:    Path as provided by the agent (may be relative or absolute).
            operation: Label used in SecurityError messages (e.g. "write", "delete").

        Returns:
            Resolved absolute Path that is safe to operate on.

        Raises:
            SecurityError: If the path is outside the workspace root or matches
                           a hard-banned pattern.
        """
        try:
            resolved = (self.root / target).resolve()
        except Exception as exc:
            raise SecurityError(
                "INVALID_PATH",
                f"Cannot resolve path '{target}': {exc}",
            ) from exc

        self._assert_within_root(target, resolved)
        self._assert_not_banned_dir(target, resolved)
        self._assert_not_banned_file(target, resolved)

        logger.debug(
            "PathJail.validate OK | root=%s target=%s resolved=%s op=%s",
            self.root, target, resolved, operation,
        )
        return resolved

    def is_safe(self, target: str) -> bool:
        """Return True if the path would pass validate(), False otherwise."""
        try:
            self.validate(target)
            return True
        except SecurityError:
            return False

    # ------------------------------------------------------------------
    # Internal validators
    # ------------------------------------------------------------------

    def _assert_within_root(self, raw: str, resolved: Path) -> None:
        root_str = str(self.root)
        resolved_str = str(resolved)
        # Use os.path.commonpath to handle cross-platform path separators and edge cases
        try:
            common = os.path.commonpath([root_str, resolved_str])
        except Exception:
            common = root_str if resolved_str.startswith(root_str) else ""
        if common != root_str:
            raise SecurityError(
                "PATH_TRAVERSAL",
                f"'{raw}' resolves to '{resolved}' which is outside workspace '{self.root}'",
            )

    def _assert_not_banned_dir(self, raw: str, resolved: Path) -> None:
        """Reject paths whose ancestry contains a hard-banned directory name."""
        try:
            relative = resolved.relative_to(self.root)
        except ValueError:
            return  # already caught by _assert_within_root
        for part in relative.parts[:-1]:  # directory components only
            for pattern in _HARD_BANNED_DIRS:
                if fnmatch(part, pattern):
                    raise SecurityError(
                        "BANNED_DIRECTORY",
                        f"'{raw}' passes through protected directory '{part}'",
                    )

    def _assert_not_banned_file(self, raw: str, resolved: Path) -> None:
        """Reject paths whose filename matches a hard-banned pattern."""
        name = resolved.name
        for pattern in _HARD_BANNED_NAMES:
            if fnmatch(name, pattern):
                raise SecurityError(
                    "BANNED_PATH",
                    f"'{raw}' targets protected file pattern '{pattern}' (name='{name}')",
                )
