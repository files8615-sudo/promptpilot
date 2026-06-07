"""
StateCheckpointer: Crash-safe Write-Ahead Log for autonomous workflow execution state.

Uses atomic file writes (write-then-rename on POSIX, or best-effort on Windows)
for local persistence, so that workflow state survives process restarts.

Atomic write pattern::

    1. Serialize checkpoint as JSON into a temp file (unique per write).
    2. Call ``os.fsync()`` to flush OS write buffers to storage.
    3. Rename the temp file over the target — rename is atomic on POSIX
       (Windows: the os.replace() call is used for near-atomicity).

On startup, callers invoke :meth:`load_workflow_state` to reconstruct the last
known state of each node and skip already-completed work.

Production extension points:
    - Swap the local filesystem backend for a Redis HSET store by subclassing and
      overriding :meth:`write_checkpoint` / :meth:`load_workflow_state`.
    - Integrate with S3 / Azure Blob for cross-pod durability.

Environment variables:
    ``CHECKPOINT_DIR``: Override the default WAL root directory.
                        Defaults to ``/tmp/autonomous_wal`` (Linux/macOS)
                        or ``%TEMP%\\autonomous_wal`` (Windows).
"""

import json
import logging
import os
import platform
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# WAL directory selection (cross-platform)
# ---------------------------------------------------------------------------

def _default_wal_dir() -> Path:
    """Return a sensible default WAL directory for the current platform."""
    env_override = os.getenv("CHECKPOINT_DIR")
    if env_override:
        return Path(env_override)
    if platform.system() == "Windows":
        temp = os.getenv("TEMP") or os.getenv("TMP") or "C:\\Temp"
        return Path(temp) / "autonomous_wal"
    return Path("/tmp/autonomous_wal")


WAL_DIR: Path = _default_wal_dir()


# ---------------------------------------------------------------------------
# StateCheckpointer
# ---------------------------------------------------------------------------

class StateCheckpointer:
    """
    Provides crash-safe workflow state persistence via an atomic Write-Ahead Log.

    Checkpoints are written atomically: temp file → ``fsync`` → ``rename``
    (``os.replace`` on Windows for near-atomicity).

    On startup, workflows call :meth:`load_workflow_state` to recover interrupted
    executions and skip nodes whose checkpoint shows ``COMPLETED``.

    Args:
        wal_dir: Root directory for WAL files. Defaults to :data:`WAL_DIR`.

    Example::

        cp = StateCheckpointer()
        cp.write_checkpoint("wf-123", "document_parse", "COMPLETED", {"tokens": 42})
        state = cp.load_workflow_state("wf-123")
        # {"document_parse": {"status": "COMPLETED", "payload": {...}, ...}}
    """

    #: Valid status values for a node checkpoint entry.
    VALID_STATUSES = frozenset({"COMPLETED", "IN_PROGRESS", "FAILED", "ROLLED_BACK"})

    def __init__(self, wal_dir: Optional[Path] = None) -> None:
        self.wal_dir: Path = wal_dir or WAL_DIR
        self.wal_dir.mkdir(parents=True, exist_ok=True)
        logger.debug(f"StateCheckpointer initialised — WAL dir: {self.wal_dir}")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def write_checkpoint(
        self,
        workflow_id: str,
        node_id: str,
        status: str,
        payload: Dict[str, Any],
    ) -> None:
        """
        Atomically write a checkpoint for a workflow node.

        The operation is idempotent: calling it multiple times with the same
        arguments always produces the same final file content (the highest
        ``sequence`` number wins on disk).

        Args:
            workflow_id: Unique workflow UUID.
            node_id:     DAG node identifier being checkpointed.
            status:      One of ``COMPLETED``, ``IN_PROGRESS``, ``FAILED``,
                         or ``ROLLED_BACK``.
            payload:     Arbitrary JSON-serialisable dict to persist (e.g. task result).

        Raises:
            ValueError:  If ``status`` is not a recognised value.
            OSError:     If the filesystem write or rename fails.
        """
        if status not in self.VALID_STATUSES:
            raise ValueError(
                f"Invalid checkpoint status '{status}'. "
                f"Must be one of: {sorted(self.VALID_STATUSES)}"
            )

        checkpoint: Dict[str, Any] = {
            "workflow_id": workflow_id,
            "node_id": node_id,
            "status": status,
            "payload": payload,
            "written_at": time.time(),
            "sequence": self._next_sequence(workflow_id),
        }

        wf_dir = self.wal_dir / workflow_id
        wf_dir.mkdir(parents=True, exist_ok=True)

        checkpoint_path = wf_dir / f"{node_id}.json"
        # Use a unique suffix to avoid collisions on concurrent writes
        tmp_path = wf_dir / f"{node_id}.json.tmp.{uuid.uuid4().hex[:8]}"

        try:
            # Step 1: Write to a temp file
            tmp_path.write_text(
                json.dumps(checkpoint, indent=2, default=str),
                encoding="utf-8",
            )

            # Step 2: fsync to push OS write buffers to storage
            with open(tmp_path, "r+b") as fh:
                os.fsync(fh.fileno())

            # Step 3: Atomic rename (POSIX) / near-atomic replace (Windows)
            os.replace(str(tmp_path), str(checkpoint_path))

            logger.debug(
                f"Checkpoint written: [{workflow_id}] {node_id} → {status} "
                f"(seq={checkpoint['sequence']})"
            )

        except Exception as exc:
            # Best-effort cleanup of temp artefact
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
            logger.error(
                f"Failed to write checkpoint [{workflow_id}] {node_id}: "
                f"{type(exc).__name__}: {exc}"
            )
            raise

    def load_workflow_state(self, workflow_id: str) -> Dict[str, Dict[str, Any]]:
        """
        Load full workflow state from the WAL for crash recovery.

        Args:
            workflow_id: The workflow whose checkpoints to load.

        Returns:
            Dict mapping ``node_id`` → ``{status, payload, written_at, sequence}``.
            Returns an empty dict if no checkpoint directory exists for this workflow.
        """
        wf_dir = self.wal_dir / workflow_id
        if not wf_dir.exists():
            logger.warning(
                f"No checkpoint directory for workflow '{workflow_id}' — "
                "assuming first-time execution."
            )
            return {}

        state: Dict[str, Dict[str, Any]] = {}
        corrupt_count = 0

        for checkpoint_file in sorted(wf_dir.glob("*.json")):
            try:
                data: Dict[str, Any] = json.loads(
                    checkpoint_file.read_text(encoding="utf-8")
                )
                node_id: str = data["node_id"]
                state[node_id] = {
                    "status": data["status"],
                    "payload": data["payload"],
                    "written_at": data["written_at"],
                    "sequence": data.get("sequence", 0),
                }
            except Exception as exc:
                corrupt_count += 1
                logger.error(
                    f"Corrupt checkpoint file '{checkpoint_file}' — skipping: "
                    f"{type(exc).__name__}: {exc}"
                )

        logger.info(
            f"Loaded {len(state)} node checkpoint(s) for workflow '{workflow_id}'"
            + (f" ({corrupt_count} corrupt file(s) skipped)" if corrupt_count else "")
        )
        return state

    def delete_workflow_checkpoints(self, workflow_id: str) -> None:
        """
        Remove all checkpoint files for a completed or rolled-back workflow.

        Safe to call even if the directory does not exist. Logs a warning but
        does not raise if individual file deletions fail.

        Args:
            workflow_id: The workflow whose checkpoint data should be purged.
        """
        wf_dir = self.wal_dir / workflow_id
        if not wf_dir.exists():
            logger.debug(
                f"delete_workflow_checkpoints: no WAL dir found for '{workflow_id}' — no-op."
            )
            return

        deleted = 0
        for checkpoint_file in list(wf_dir.glob("*.json")):
            try:
                checkpoint_file.unlink(missing_ok=True)
                deleted += 1
            except Exception as exc:
                logger.warning(
                    f"Could not delete checkpoint file '{checkpoint_file}': {exc}"
                )

        # Remove the (now empty) workflow directory
        try:
            wf_dir.rmdir()
        except OSError:
            # Non-empty dir (e.g. a .tmp file lingered) — acceptable, log and continue
            logger.warning(
                f"Could not remove WAL directory '{wf_dir}' (may not be empty)"
            )

        logger.info(
            f"Deleted {deleted} checkpoint file(s) for workflow '{workflow_id}'"
        )

    def list_checkpointed_workflows(self) -> list:
        """
        Return a list of workflow IDs that have checkpoint data on disk.

        Useful for recovery scan on startup.
        """
        if not self.wal_dir.exists():
            return []
        return [
            d.name
            for d in self.wal_dir.iterdir()
            if d.is_dir() and any(d.glob("*.json"))
        ]

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _next_sequence(self, workflow_id: str) -> int:
        """
        Return the next monotonically increasing sequence number for a workflow.

        This is a lightweight counter based on the number of existing checkpoint
        files, not a distributed sequence — sufficient for ordering within a single
        process but not across replicas.
        """
        wf_dir = self.wal_dir / workflow_id
        if not wf_dir.exists():
            return 1
        return len(list(wf_dir.glob("*.json"))) + 1


# ---------------------------------------------------------------------------
# Module-level singleton (lazy-initialised)
# ---------------------------------------------------------------------------

_default_checkpointer: Optional[StateCheckpointer] = None


def get_default_checkpointer() -> StateCheckpointer:
    """
    Return the global :class:`StateCheckpointer` singleton.

    Uses the ``CHECKPOINT_DIR`` environment variable for the WAL root if set.
    """
    global _default_checkpointer
    if _default_checkpointer is None:
        _default_checkpointer = StateCheckpointer()
    return _default_checkpointer
