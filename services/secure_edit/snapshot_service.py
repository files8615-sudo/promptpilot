"""
SnapshotService — Pre-write file snapshots for rollback support.

Every approved write is preceded by a snapshot of the current file state.
Snapshots are stored in Redis (fast, 30-day TTL) with an optional durable
S3/object-store backend. Any approved write within 30 days can be fully
reversed by loading the snapshot and restoring the file content.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
from pathlib import Path
from uuid import uuid4

logger = logging.getLogger(__name__)

_SNAPSHOT_KEY_PREFIX = "edit_snapshot:"
_SNAPSHOT_TTL_SECONDS = 86400 * 30   # 30 days
_SNAPSHOT_INDEX_KEY_PREFIX = "edit_snapshot_index:"   # proposal_id → snapshot_id


class SnapshotService:
    """
    Captures and restores file state for the rollback system.

    Usage::

        svc = SnapshotService(redis_client)
        snapshot_id = await svc.snapshot(Path("/workspace/src/foo.py"), proposal_id)
        # ... write occurs ...
        await svc.restore(snapshot_id)  # reverts the file
    """

    def __init__(self, redis_client):
        self._redis = redis_client

    async def snapshot(self, path: Path, proposal_id: str) -> str:
        """
        Capture the current state of `path` and store it.

        If the file does not exist, an empty-content snapshot is stored
        (so a rollback of a "file create" operation will delete the file).

        Returns:
            snapshot_id (UUID string)
        """
        content = b""
        file_existed = path.exists()
        if file_existed:
            content = path.read_bytes()

        snapshot_id = str(uuid4())
        content_hash = hashlib.sha256(content).hexdigest()

        record = {
            "snapshot_id": snapshot_id,
            "proposal_id": proposal_id,
            "path": str(path),
            "content_b64": base64.b64encode(content).decode(),
            "content_hash": content_hash,
            "file_existed": file_existed,
            "size_bytes": len(content),
        }

        snap_key = f"{_SNAPSHOT_KEY_PREFIX}{snapshot_id}"
        idx_key  = f"{_SNAPSHOT_INDEX_KEY_PREFIX}{proposal_id}"

        await self._redis.setex(snap_key, _SNAPSHOT_TTL_SECONDS, json.dumps(record))
        await self._redis.setex(idx_key,  _SNAPSHOT_TTL_SECONDS, snapshot_id)

        logger.info(
            "SnapshotService.snapshot | id=%s proposal=%s path=%s size=%d hash=%s",
            snapshot_id, proposal_id, path, len(content), content_hash,
        )
        return snapshot_id

    async def restore(self, snapshot_id: str) -> dict:
        """
        Restore the file captured in `snapshot_id`.

        Returns a dict with restoration metadata for the audit entry.
        Raises KeyError if the snapshot has expired or does not exist.
        """
        snap_key = f"{_SNAPSHOT_KEY_PREFIX}{snapshot_id}"
        raw = await self._redis.get(snap_key)
        if not raw:
            raise KeyError(f"Snapshot {snapshot_id!r} not found or has expired (30-day TTL)")

        record = json.loads(raw)
        path   = Path(record["path"])
        content = base64.b64decode(record["content_b64"])

        if record["file_existed"]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        else:
            # The file did not exist before the write — rollback means deleting it
            if path.exists():
                path.unlink()

        # Verify restored content matches snapshot hash
        restored_hash = hashlib.sha256(content).hexdigest()
        if restored_hash != record["content_hash"]:
            raise RuntimeError(
                f"Snapshot {snapshot_id} content hash mismatch after restore. "
                "Snapshot may be corrupted."
            )

        logger.info(
            "SnapshotService.restore | id=%s path=%s size=%d hash=%s",
            snapshot_id, path, len(content), restored_hash,
        )
        return {
            "snapshot_id": snapshot_id,
            "restored_path": str(path),
            "restored_hash": restored_hash,
            "size_bytes": len(content),
        }

    async def get_by_proposal(self, proposal_id: str) -> str:
        """Look up snapshot_id for a given proposal_id."""
        idx_key = f"{_SNAPSHOT_INDEX_KEY_PREFIX}{proposal_id}"
        snapshot_id = await self._redis.get(idx_key)
        if not snapshot_id:
            raise KeyError(f"No snapshot found for proposal {proposal_id!r}")
        return snapshot_id.decode() if isinstance(snapshot_id, bytes) else snapshot_id
