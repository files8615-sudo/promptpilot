"""
AtomicWriteService — Integrity-verified, single-write execution.

Applies an approved EditProposal to the filesystem. The write is:
  - Preceded by a diff_hash re-verification (tamper detection)
  - Written to a temp file then atomically moved (prevents partial writes)
  - Post-verified by reading back and hashing the written content
"""
from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from pathlib import Path
from typing import Tuple

from .models import EditProposal

logger = logging.getLogger(__name__)


class WriteIntegrityError(IOError):
    pass


class AtomicWriteService:
    """Executes the filesystem write for an approved EditProposal."""

    async def execute(self, proposal: EditProposal) -> Tuple[Path, int, str]:
        """
        Apply the proposal's change atomically.

        Returns:
            (resolved_path, bytes_written, content_sha256)
        """
        # Re-verify diff integrity immediately before touching the filesystem
        proposal.verify_integrity()

        target = Path(proposal.target_path)
        target.parent.mkdir(parents=True, exist_ok=True)

        if proposal.tool_name == "file_delete":
            return await self._delete(target, proposal)
        elif proposal.tool_name in ("file_patch",):
            return await self._apply_patch(target, proposal)
        else:
            # file_write / file_create
            return await self._write(target, proposal)

    async def _write(self, target: Path, proposal: EditProposal) -> Tuple[Path, int, str]:
        """Write new content from the proposal diff (full-file replacement)."""
        # Extract content: for full writes the diff contains the new file lines
        new_content = self._extract_new_content_from_diff(proposal.diff_unified)
        encoded = new_content.encode("utf-8")
        return await self._atomic_write_bytes(target, encoded)

    async def _apply_patch(self, target: Path, proposal: EditProposal) -> Tuple[Path, int, str]:
        """Apply a unified diff patch to an existing file."""
        import subprocess
        existing = target.read_text(encoding="utf-8") if target.exists() else ""

        # Write patch to temp file, apply via `patch` utility
        with tempfile.NamedTemporaryFile(mode="w", suffix=".patch", delete=False) as pf:
            pf.write(proposal.diff_unified)
            patch_path = pf.name

        with tempfile.NamedTemporaryFile(mode="w", suffix=".orig", delete=False) as of:
            of.write(existing)
            orig_path = of.name

        try:
            result = subprocess.run(
                ["patch", "--quiet", orig_path, patch_path],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode != 0:
                logger.warning("patch failed: %s", result.stderr)
                # Fallback: apply diff via Python difflib
                new_content = self._apply_diff_python(existing, proposal.diff_unified)
            else:
                new_content = Path(orig_path).read_text(encoding="utf-8")
        finally:
            for p in (patch_path, orig_path):
                try:
                    os.unlink(p)
                except OSError:
                    pass

        return await self._atomic_write_bytes(target, new_content.encode("utf-8"))

    async def _delete(self, target: Path, proposal: EditProposal) -> Tuple[Path, int, str]:
        """Delete a file (only reachable for CRITICAL-approved delete proposals)."""
        size = target.stat().st_size if target.exists() else 0
        if target.exists():
            target.unlink()
        logger.info("AtomicWrite DELETE | path=%s", target)
        return target, size, hashlib.sha256(b"").hexdigest()

    async def _atomic_write_bytes(self, target: Path, data: bytes) -> Tuple[Path, int, str]:
        """Write bytes to target atomically using a temp-file + rename."""
        tmp_fd, tmp_path = tempfile.mkstemp(
            dir=target.parent, prefix=f".{target.name}.tmp_"
        )
        try:
            with os.fdopen(tmp_fd, "wb") as f:
                f.write(data)
            os.replace(tmp_path, target)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

        # Post-write integrity verification
        written = target.read_bytes()
        if written != data:
            raise WriteIntegrityError(
                f"Post-write verification failed for {target}: "
                "written bytes do not match intended content"
            )

        content_hash = hashlib.sha256(written).hexdigest()
        logger.info(
            "AtomicWrite WRITE | path=%s bytes=%d hash=%s",
            target, len(data), content_hash,
        )
        return target, len(data), content_hash

    def _extract_new_content_from_diff(self, diff: str) -> str:
        """Extract added lines from a unified diff (+ lines, no header)."""
        lines = []
        for line in diff.splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                lines.append(line[1:])
        return "\n".join(lines)

    def _apply_diff_python(self, original: str, diff: str) -> str:
        """Pure-Python fallback: reconstruct new file from unified diff."""
        # Simple line-based patch application
        orig_lines = original.splitlines(keepends=True)
        result = list(orig_lines)
        offset = 0
        for line in diff.splitlines():
            if line.startswith("---") or line.startswith("+++") or line.startswith("@@"):
                continue
            if line.startswith("+"):
                result.insert(offset, line[1:] + "\n")
                offset += 1
            elif line.startswith("-"):
                if offset < len(result):
                    result.pop(offset)
        return "".join(result)
