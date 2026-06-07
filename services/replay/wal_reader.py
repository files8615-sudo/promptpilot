"""
WALReader: Reads Write-Ahead Log for deterministic workflow replay and crash recovery.
Used by AsyncDAGExecutor on startup to reconstruct execution state after a crash.
"""
import json
import logging
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional

logger = logging.getLogger(__name__)

# Import the canonical WAL directory from the writer module
try:
    from services.replay.wal_writer import WAL_BASE_DIR
except ImportError:
    import os
    WAL_BASE_DIR = Path(os.getenv("WAL_DIR", "/tmp/execution_wal"))


class WALReader:
    """
    Reads execution events from the WAL for crash recovery and deterministic replay.

    Usage::

        reader = WALReader()
        for event in reader.replay_workflow("wf-123"):
            print(event["node_id"], event["event_type"])

        # Crash recovery
        node_states = reader.get_last_committed_state("wf-123")
        # {"parse": "node_completed", "sentiment": "node_failed"}
    """

    def __init__(self, wal_dir: Optional[Path] = None):
        self.wal_dir = wal_dir or WAL_BASE_DIR

    def replay_workflow(
        self, workflow_id: str, from_seq: int = 0
    ) -> Generator[Dict[str, Any], None, None]:
        """
        Yield all WAL events for a workflow in strict sequence order.

        Args:
            workflow_id: The workflow to replay.
            from_seq:    Start from this sequence number (0 = from beginning).
        """
        wal_path = self.wal_dir / f"{workflow_id}.wal.jsonl"
        if not wal_path.exists():
            logger.warning(f"WALReader: No WAL found for workflow '{workflow_id}'")
            return

        try:
            with open(wal_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                        if entry.get("sequence", 0) >= from_seq:
                            yield entry
                    except json.JSONDecodeError as exc:
                        logger.error(f"WALReader: Corrupt entry in '{workflow_id}': {exc}")
        except Exception as exc:
            logger.error(f"WALReader: Failed to read WAL for '{workflow_id}': {exc}")

    def get_last_committed_state(self, workflow_id: str) -> Dict[str, str]:
        """
        Return the last known status of each node from the WAL.
        Used for crash recovery: nodes in 'node_completed' state skip re-execution.

        Returns::

            {"parse": "node_completed", "sentiment": "node_failed"}
        """
        node_states: Dict[str, str] = {}
        for event in self.replay_workflow(workflow_id):
            node_id = event.get("node_id", "")
            event_type = event.get("event_type", "")
            if node_id:
                node_states[node_id] = event_type
        return node_states

    def list_workflows(self) -> List[str]:
        """List all workflow IDs that have WAL files in this directory."""
        return [
            f.name.replace(".wal.jsonl", "")
            for f in self.wal_dir.glob("*.wal.jsonl")
            if f.is_file()
        ]

    def get_wal_stats(self, workflow_id: str) -> Dict[str, Any]:
        """Return basic statistics about a workflow's WAL file."""
        wal_path = self.wal_dir / f"{workflow_id}.wal.jsonl"
        if not wal_path.exists():
            return {"workflow_id": workflow_id, "exists": False}

        events = list(self.replay_workflow(workflow_id))
        event_types = {}
        for e in events:
            et = e.get("event_type", "unknown")
            event_types[et] = event_types.get(et, 0) + 1

        return {
            "workflow_id": workflow_id,
            "exists": True,
            "total_events": len(events),
            "event_types": event_types,
            "file_size_bytes": wal_path.stat().st_size,
            "first_event_at": events[0].get("written_at") if events else None,
            "last_event_at": events[-1].get("written_at") if events else None,
        }
