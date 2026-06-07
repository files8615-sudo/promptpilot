"""
services.disaster_recovery.redis_dr
=====================================
Redis-specific disaster-recovery helpers.

Classes
-------
RedisBackupValidator          – validates the Redis RDB/AOF backup file on disk
RedisReplicaFailoverController – inspects replica lag and promote readiness
RedisMemoryFallback            – thread-safe in-memory dict fallback for Redis

Top-level function
------------------
run_redis_dr_check()  – runs both validators and returns a combined report
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# RedisBackupValidator
# ---------------------------------------------------------------------------

class RedisBackupValidator:
    """
    Validates the on-disk Redis backup (RDB / AOF) file.

    Environment variables
    ---------------------
    REDIS_BACKUP_PATH – path to the Redis backup file.
                        Default: ``./backups/redis-latest.rdb``

    The validator checks existence, file size, modification age, and – if a
    companion ``.sha256`` file exists – verifies the checksum.
    """

    def __init__(self) -> None:
        self.backup_path = Path(
            os.getenv("REDIS_BACKUP_PATH", "./backups/redis-latest.rdb")
        )
        self.checksum_path = Path(str(self.backup_path) + ".sha256")

    # ------------------------------------------------------------------
    def validate(self) -> Dict[str, Any]:
        """
        Returns
        -------
        dict with keys:
            valid        – True if file exists and checks passed
            file_path    – str path to the backup file
            size_mb      – file size in megabytes
            age_seconds  – seconds since last modification
            checksum_ok  – True if checksum verified (or no checksum file)
        """
        result: Dict[str, Any] = {
            "valid": False,
            "file_path": str(self.backup_path),
            "size_mb": 0.0,
            "age_seconds": float("inf"),
            "checksum_ok": False,
        }

        if not self.backup_path.exists():
            logger.warning(
                "RedisBackupValidator: backup file not found: %s", self.backup_path
            )
            return result

        stat = self.backup_path.stat()
        result["size_mb"] = round(stat.st_size / (1024 * 1024), 4)
        result["age_seconds"] = round(time.time() - stat.st_mtime, 2)

        # Checksum verification
        if self.checksum_path.exists():
            sha256 = hashlib.sha256()
            try:
                with open(self.backup_path, "rb") as fh:
                    for chunk in iter(lambda: fh.read(65536), b""):
                        sha256.update(chunk)
                computed = sha256.hexdigest()
                stored = self.checksum_path.read_text().strip().split()[0]
                result["checksum_ok"] = computed.lower() == stored.lower()
            except OSError as exc:
                logger.error("RedisBackupValidator checksum error: %s", exc)
                result["checksum_ok"] = False
        else:
            # No companion checksum file – treat as unverified but not failed
            result["checksum_ok"] = True

        result["valid"] = result["checksum_ok"] and result["size_mb"] > 0
        logger.info(
            "RedisBackupValidator: valid=%s size_mb=%.2f age_sec=%.0f",
            result["valid"],
            result["size_mb"],
            result["age_seconds"],
        )
        return result


# ---------------------------------------------------------------------------
# RedisReplicaFailoverController
# ---------------------------------------------------------------------------

class RedisReplicaFailoverController:
    """
    Checks Redis replication lag and readiness to promote a replica.

    Environment variables
    ---------------------
    REDIS_REPLICA_URL – URL of the Redis replica (e.g. redis://replica:6379/0).
                        Falls back to REDIS_URL if not set.
                        If neither is set, returns a "no replica" report.
    """

    # Maximum replication lag (bytes) that we consider acceptable for promotion
    _MAX_ACCEPTABLE_LAG_BYTES: int = 1_000_000  # 1 MB

    def __init__(self) -> None:
        replica_url = os.getenv("REDIS_REPLICA_URL") or os.getenv("REDIS_URL")
        self._replica_url: Optional[str] = replica_url

    # ------------------------------------------------------------------
    def check(self) -> Dict[str, Any]:
        """
        Returns
        -------
        dict with keys:
            replica_connected     – bool
            replication_lag_bytes – int (raw lag from INFO replication)
            replication_lag_seconds – estimated lag in seconds (if available)
            can_promote           – bool
            reason                – str explanation (on failure)
        """
        if not self._replica_url:
            return {
                "replica_connected": False,
                "reason": "no_replica_configured",
                "replication_lag_bytes": None,
                "replication_lag_seconds": None,
                "can_promote": False,
            }

        try:
            import redis as _redis  # type: ignore[import]

            client = _redis.from_url(self._replica_url, socket_connect_timeout=5)
            info = client.info("replication")
            client.close()

            role = info.get("role", "unknown")
            connected_slaves = info.get("connected_slaves", 0)

            # Extract lag from slave0 info if master, or from master_last_io if replica
            lag_bytes: Optional[int] = None
            lag_seconds: Optional[float] = None

            if role == "slave":
                # We're connected to a replica directly
                lag_bytes = info.get("master_repl_offset", 0) - info.get(
                    "slave_repl_offset", 0
                ) if ("master_repl_offset" in info and "slave_repl_offset" in info) else 0
                lag_seconds = info.get("master_last_io_seconds_ago")
                replica_connected = True
            elif role == "master":
                # Connected to master – check slave info
                slave_info = info.get("slave0", "")
                if slave_info:
                    # slave0=ip=x,port=y,state=online,offset=z,lag=0
                    parts = dict(
                        kv.split("=", 1)
                        for kv in slave_info.split(",")
                        if "=" in kv
                    )
                    lag_bytes = int(
                        info.get("master_repl_offset", 0)
                    ) - int(parts.get("offset", 0))
                    lag_seconds = float(parts.get("lag", 0))
                    replica_connected = True
                else:
                    replica_connected = False
            else:
                replica_connected = False

            can_promote = replica_connected and (
                lag_bytes is None or lag_bytes <= self._MAX_ACCEPTABLE_LAG_BYTES
            )

            result = {
                "replica_connected": replica_connected,
                "replication_lag_bytes": lag_bytes,
                "replication_lag_seconds": lag_seconds,
                "can_promote": can_promote,
                "redis_role": role,
            }
            logger.info(
                "RedisReplicaFailoverController: connected=%s lag_bytes=%s can_promote=%s",
                replica_connected,
                lag_bytes,
                can_promote,
            )
            return result

        except Exception as exc:
            logger.error("RedisReplicaFailoverController error: %s", exc)
            return {
                "replica_connected": False,
                "reason": str(exc),
                "replication_lag_bytes": None,
                "replication_lag_seconds": None,
                "can_promote": False,
            }


# ---------------------------------------------------------------------------
# RedisMemoryFallback
# ---------------------------------------------------------------------------

class RedisMemoryFallback:
    """
    Thread-safe in-memory dictionary fallback for critical state when Redis
    is unavailable.

    Supports TTL via timestamp tracking.  Expired keys silently return None.

    Methods
    -------
    get(key)              – returns value or None (respects TTL)
    set(key, value, ttl)  – stores value with optional TTL in seconds
    delete(key)           – removes key; returns True if it existed
    """

    def __init__(self) -> None:
        self._store: Dict[str, Any] = {}          # key -> value
        self._expiry: Dict[str, float] = {}       # key -> expiry epoch (0 = no TTL)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    def get(self, key: str) -> Optional[Any]:
        """Return the value for *key*, or None if missing / expired."""
        with self._lock:
            if key not in self._store:
                return None
            exp = self._expiry.get(key, 0.0)
            if exp and time.time() > exp:
                # TTL expired – evict lazily
                del self._store[key]
                del self._expiry[key]
                return None
            return self._store[key]

    # ------------------------------------------------------------------
    def set(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        """Store *value* under *key* with an optional TTL (seconds)."""
        with self._lock:
            self._store[key] = value
            if ttl is not None and ttl > 0:
                self._expiry[key] = time.time() + ttl
            else:
                self._expiry[key] = 0.0

    # ------------------------------------------------------------------
    def delete(self, key: str) -> bool:
        """Remove *key* from the store.  Returns True if it was present."""
        with self._lock:
            existed = key in self._store
            self._store.pop(key, None)
            self._expiry.pop(key, None)
            return existed

    # ------------------------------------------------------------------
    def __len__(self) -> int:
        with self._lock:
            return len(self._store)

    def __repr__(self) -> str:  # pragma: no cover
        with self._lock:
            return f"RedisMemoryFallback(size={len(self._store)})"


# ---------------------------------------------------------------------------
# run_redis_dr_check  (synchronous orchestrator)
# ---------------------------------------------------------------------------

def run_redis_dr_check() -> Dict[str, Any]:
    """
    Runs RedisBackupValidator and RedisReplicaFailoverController.

    Returns
    -------
    dict with keys:
        backup   – result of RedisBackupValidator.validate()
        replica  – result of RedisReplicaFailoverController.check()
        overall_ok – True if backup is valid and (replica is connected or
                     no replica is configured)
    """
    backup_validator = RedisBackupValidator()
    replica_controller = RedisReplicaFailoverController()

    backup_result = backup_validator.validate()
    replica_result = replica_controller.check()

    # overall_ok: backup must be valid; replica issues are non-fatal when none configured
    no_replica = replica_result.get("reason") == "no_replica_configured"
    replica_ok = replica_result.get("replica_connected", False) or no_replica

    overall_ok = backup_result["valid"] and replica_ok

    combined: Dict[str, Any] = {
        "backup": backup_result,
        "replica": replica_result,
        "overall_ok": overall_ok,
    }
    logger.info(
        "run_redis_dr_check: backup_valid=%s replica_ok=%s overall=%s",
        backup_result["valid"],
        replica_ok,
        overall_ok,
    )
    return combined
