"""
WALWriter: Write-Ahead Log writer for deterministic autonomous execution replay.
Appends events to a per-workflow JSONL file with atomic writes (temp+rename) and fsync.
Provides idempotency via content-addressed key deduplication.
"""
import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

WAL_BASE_DIR = Path(os.getenv("WAL_DIR", "/tmp/execution_wal"))


class WALWriter:
    """
    Atomic Write-Ahead Log for autonomous execution events.

    Each workflow gets its own WAL file: ``{workflow_id}.wal.jsonl``
    Each write is atomic (temp file → fsync → rename) to prevent partial writes.
    Duplicate events (same idempotency_key) are silently skipped.

    Event types:
    - ``workflow_started``:  First event in a new workflow execution
    - ``node_started``:      Node dispatched for execution
    - ``node_completed``:    Node finished successfully (replay will skip re-execution)
    - ``node_failed``:       Node failed (replay will re-execute)
    - ``workflow_completed``: All nodes finished
    - ``workflow_rolled_back``: Rollback completed

    Usage::

        writer = WALWriter()
        writer.write_event("wf-123", "parse", "node_started", {"raw_prompt": "..."})
        writer.write_event("wf-123", "parse", "node_completed", {"tokens": 42})
    """

    def __init__(self, wal_dir: Optional[Path] = None):
        self.wal_dir = wal_dir or WAL_BASE_DIR
        self.wal_dir.mkdir(parents=True, exist_ok=True)

    def write_event(
        self,
        workflow_id: str,
        node_id: str,
        event_type: str,
        payload: Dict[str, Any],
        sequence: Optional[int] = None,
        idempotency_key: Optional[str] = None,
    ) -> int:
        """
        Append an execution event to the workflow WAL.

        Returns the sequence number assigned to this event.
        Idempotent: duplicate idempotency_key events are skipped (returns existing seq).
        """
        wal_path = self.wal_dir / f"{workflow_id}.wal.jsonl"
        seq = sequence if sequence is not None else self._next_sequence(wal_path)
        idem_key = idempotency_key or f"{workflow_id}:{node_id}:{event_type}:{seq}"

        # Idempotency check
        if self._is_duplicate(wal_path, idem_key):
            logger.debug(f"WAL: Duplicate event skipped: {idem_key}")
            return seq

        entry = {
            "sequence": seq,
            "workflow_id": workflow_id,
            "node_id": node_id,
            "event_type": event_type,
            "payload": payload,
            "idempotency_key": idem_key,
            "written_at": time.time(),
        }

        line = json.dumps(entry, separators=(",", ":")) + "\n"
        tmp_path = self.wal_dir / f"{workflow_id}.tmp.{uuid.uuid4().hex[:8]}"

        try:
            existing = wal_path.read_text(encoding="utf-8") if wal_path.exists() else ""
            tmp_path.write_text(existing + line, encoding="utf-8")
            with open(tmp_path, "r+b") as f:
                os.fsync(f.fileno())
            tmp_path.rename(wal_path)
            logger.debug(f"WAL[{workflow_id}]: seq={seq} {node_id}/{event_type} written")
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            logger.error(f"WAL write failed for {workflow_id}: {exc}")
            raise

        return seq

    def _next_sequence(self, wal_path: Path) -> int:
        if not wal_path.exists():
            return 1
        with open(wal_path, "r", encoding="utf-8") as f:
            return sum(1 for _ in f) + 1

    def _is_duplicate(self, wal_path: Path, idem_key: str) -> bool:
        if not wal_path.exists():
            return False
        try:
            with open(wal_path, "r", encoding="utf-8") as f:
                for line in f:
                    if json.loads(line).get("idempotency_key") == idem_key:
                        return True
        except Exception:
            pass
        return False
