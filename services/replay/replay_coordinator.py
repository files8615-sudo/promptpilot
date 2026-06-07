"""
ReplayCoordinator: Orchestrates deterministic cross-region workflow replay.
Ensures replayed events produce identical outcomes via content hashing.
"""
import hashlib
import json
import logging
import time
from typing import Any, Callable, Dict, Optional

from services.replay.wal_reader import WALReader

logger = logging.getLogger(__name__)


def _hash_payload(payload: Any) -> str:
    """Deterministic SHA-256 hash of a payload for replay validation."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


class ReplayCoordinator:
    """
    Coordinates deterministic replay of autonomous workflow execution.

    Key guarantees:
    - Events replayed in strict sequence order (WAL is ordered)
    - 'node_completed' nodes are skipped (exactly-once semantics)
    - 'node_started' and 'node_failed' nodes are re-executed
    - Replay outputs are validated against original payload hashes
    - Non-determinism is detected and logged as a warning

    Usage::

        async def my_executor(node_id, context):
            # Execute node and return result dict
            return {"result": "ok"}

        coordinator = ReplayCoordinator()
        results = await coordinator.replay_workflow("wf-123", my_executor)
        report = coordinator.get_determinism_report(results)
    """

    def __init__(self, wal_dir=None):
        self.reader = WALReader(wal_dir)

    async def replay_workflow(
        self,
        workflow_id: str,
        executor_fn: Callable[[str, Dict], Any],
        from_seq: int = 0,
        validate_hashes: bool = True,
    ) -> Dict[str, Any]:
        """
        Replay a workflow from the WAL.

        Args:
            workflow_id:     The workflow to replay.
            executor_fn:     ``async def fn(node_id: str, context: dict) -> result``
            from_seq:        Start replay from this sequence number (0 = beginning).
            validate_hashes: Whether to validate replay outputs match original hashes.

        Returns:
            Dict of ``{node_id: {status, payload, hash, replayed}}``
        """
        node_states = self.reader.get_last_committed_state(workflow_id)
        logger.info(
            f"[{workflow_id}] Replay starting from seq={from_seq},"
            f" known nodes: {list(node_states.keys())}"
        )

        replay_results: Dict[str, Any] = {}
        start = time.time()

        for event in self.reader.replay_workflow(workflow_id, from_seq):
            node_id = event["node_id"]
            event_type = event["event_type"]
            original_payload = event.get("payload", {})
            original_hash = _hash_payload(original_payload)

            if event_type == "node_completed":
                # Already done — skip (exactly-once guarantee)
                replay_results[node_id] = {
                    "status": "skipped",
                    "payload": original_payload,
                    "original_hash": original_hash,
                    "replayed": False,
                    "reason": "already_completed",
                }
                logger.debug(f"[{workflow_id}] Skipping completed node: {node_id}")

            elif event_type in ("node_started", "node_failed"):
                # Re-execute
                try:
                    result = await executor_fn(node_id, original_payload)
                    result_hash = _hash_payload(result)
                    hash_match = (result_hash == original_hash) if validate_hashes else True

                    if validate_hashes and not hash_match:
                        logger.warning(
                            f"[{workflow_id}] Non-determinism in node '{node_id}': "
                            f"original={original_hash} replay={result_hash}"
                        )

                    replay_results[node_id] = {
                        "status": "replayed",
                        "payload": result,
                        "original_hash": original_hash,
                        "replay_hash": result_hash,
                        "hash_match": hash_match,
                        "replayed": True,
                    }
                except Exception as exc:
                    logger.error(f"[{workflow_id}] Replay failed for '{node_id}': {exc}")
                    replay_results[node_id] = {
                        "status": "replay_failed",
                        "error": str(exc),
                        "replayed": False,
                    }

        duration = time.time() - start
        logger.info(
            f"[{workflow_id}] Replay completed in {duration:.2f}s: "
            f"{len(replay_results)} nodes processed"
        )
        return replay_results

    def get_determinism_report(self, replay_results: Dict[str, Any]) -> Dict[str, Any]:
        """Generate a determinism validation report from replay results."""
        total = len(replay_results)
        replayed = sum(1 for r in replay_results.values() if r.get("replayed"))
        hash_matches = sum(1 for r in replay_results.values() if r.get("hash_match", True))
        non_det = replayed - hash_matches

        return {
            "total_nodes": total,
            "replayed_nodes": replayed,
            "skipped_nodes": total - replayed,
            "hash_validated": hash_matches,
            "non_deterministic": non_det,
            "determinism_score": round(hash_matches / max(replayed, 1), 4),
            "verdict": (
                "DETERMINISTIC"
                if non_det == 0
                else f"WARNING: {non_det} non-deterministic node(s)"
            ),
        }
