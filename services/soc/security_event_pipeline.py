"""
Security Event Pipeline -- Phase 2 SOC

Ingests security events from across the platform, maps them to MITRE ATT&CK,
persists them to the dedicated security_events table, and feeds the ThreatScorer.

DB schema (auto-created on first use):
    security_events(id, event_type, tenant_id, user_id, ip_address,
                    severity, timestamp, details_json, mitre_tactic, raw_path)

Env vars:
    DATABASE_URL  (SQLAlchemy async URL, e.g. postgresql+asyncpg://...)
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ── MITRE ATT&CK mapping ───────────────────────────────────────────────────
MITRE_MAPPING: dict[str, str] = {
    "auth_failure":          "T1110 - Brute Force",
    "bypass_attempt":        "T1078 - Valid Accounts",
    "rate_limit_exceeded":   "T1498 - Network DoS",
    "cross_tenant_access":   "T1078.003 - Cloud Accounts",
    "privilege_escalation":  "T1068 - Exploitation for Privilege Escalation",
    "token_reuse":           "T1539 - Steal Web Session Cookie",
    "billing_anomaly":       "T1496 - Resource Hijacking",
    "suspicious_user_agent": "T1071 - Application Layer Protocol",
}


class SecurityEventSeverity(str, Enum):
    LOW      = "LOW"
    MEDIUM   = "MEDIUM"
    HIGH     = "HIGH"
    CRITICAL = "CRITICAL"


@dataclass
class SecurityEvent:
    event_type:   str
    tenant_id:    Optional[str]              = None
    user_id:      Optional[str]              = None
    ip_address:   Optional[str]              = None
    severity:     SecurityEventSeverity      = SecurityEventSeverity.MEDIUM
    timestamp:    datetime                   = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    details:      dict                       = field(default_factory=dict)
    mitre_tactic: Optional[str]              = None
    raw_path:     Optional[str]              = None


# ── DDL ───────────────────────────────────────────────────────────────────
CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS security_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type   TEXT        NOT NULL,
    tenant_id    TEXT,
    user_id      TEXT,
    ip_address   TEXT,
    severity     TEXT        NOT NULL DEFAULT 'MEDIUM',
    timestamp    DATETIME    NOT NULL,
    details_json TEXT        NOT NULL DEFAULT '{}',
    mitre_tactic TEXT,
    raw_path     TEXT
);
CREATE INDEX IF NOT EXISTS ix_se_tenant_id  ON security_events (tenant_id);
CREATE INDEX IF NOT EXISTS ix_se_timestamp  ON security_events (timestamp);
CREATE INDEX IF NOT EXISTS ix_se_severity   ON security_events (severity);
"""

# For PostgreSQL (the statements above cover SQLite; for Postgres use SERIAL / JSONB)
CREATE_TABLE_SQL_PG = """
CREATE TABLE IF NOT EXISTS security_events (
    id           BIGSERIAL   PRIMARY KEY,
    event_type   TEXT        NOT NULL,
    tenant_id    TEXT,
    user_id      TEXT,
    ip_address   TEXT,
    severity     TEXT        NOT NULL DEFAULT 'MEDIUM',
    timestamp    TIMESTAMPTZ NOT NULL,
    details_json JSONB       NOT NULL DEFAULT '{}',
    mitre_tactic TEXT,
    raw_path     TEXT
);
CREATE INDEX IF NOT EXISTS ix_se_tenant_id  ON security_events (tenant_id);
CREATE INDEX IF NOT EXISTS ix_se_timestamp  ON security_events (timestamp);
CREATE INDEX IF NOT EXISTS ix_se_severity   ON security_events (severity);
"""


def _make_engine(database_url: str):
    """Create an async SQLAlchemy engine for the given URL."""
    try:
        from sqlalchemy.ext.asyncio import create_async_engine  # type: ignore
        return create_async_engine(database_url, pool_pre_ping=True)
    except Exception as exc:
        logger.warning("Could not create async engine: %s -- using sync fallback", exc)
        return None


def _make_sync_engine(database_url: str):
    try:
        from sqlalchemy import create_engine  # type: ignore
        # strip async driver prefix for sync
        url = database_url.replace("+asyncpg", "").replace("+aiosqlite", "")
        return create_engine(url)
    except Exception:
        return None


class SecurityEventPipeline:
    """Async pipeline for ingesting and persisting security events."""

    def __init__(self) -> None:
        self._db_url: str = os.getenv("DATABASE_URL", "sqlite:///./app.db")
        # Normalise sqlite URL for aiosqlite
        if self._db_url.startswith("sqlite:///") and "+aiosqlite" not in self._db_url:
            self._db_url = self._db_url.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
        self._engine = None
        self._table_ensured = False

    def _get_engine(self):
        if self._engine is None:
            self._engine = _make_engine(self._db_url)
        return self._engine

    async def ensure_table(self) -> None:
        """Create security_events table + indexes if they do not exist."""
        if self._table_ensured:
            return
        engine = self._get_engine()
        if engine is None:
            return
        is_pg = "postgresql" in self._db_url
        ddl = CREATE_TABLE_SQL_PG if is_pg else CREATE_TABLE_SQL
        try:
            from sqlalchemy.ext.asyncio import AsyncEngine  # type: ignore
            from sqlalchemy import text  # type: ignore
            async with engine.begin() as conn:
                for stmt in ddl.strip().split(";"):
                    stmt = stmt.strip()
                    if stmt:
                        await conn.execute(text(stmt))
            self._table_ensured = True
        except Exception as exc:
            logger.warning("ensure_table failed: %s", exc)

    async def emit(self, event: SecurityEvent) -> None:
        """Persist an event and feed it to the ThreatScorer."""
        # Enrich with MITRE mapping
        if event.mitre_tactic is None:
            event.mitre_tactic = MITRE_MAPPING.get(event.event_type)

        # Log at appropriate level
        log_fn = (
            logger.critical if event.severity == SecurityEventSeverity.CRITICAL
            else logger.warning if event.severity == SecurityEventSeverity.HIGH
            else logger.info
        )
        log_fn(
            "SECURITY_EVENT type=%s severity=%s tenant=%s mitre=%s",
            event.event_type,
            event.severity.value,
            event.tenant_id,
            event.mitre_tactic,
        )

        await self.ensure_table()
        await self._persist(event)

        # Feed threat scorer asynchronously
        if event.tenant_id:
            try:
                from services.soc.threat_scorer import get_threat_scorer
                scorer = get_threat_scorer()
                await scorer.record_event(event.tenant_id, event.event_type)
            except Exception as exc:
                logger.debug("ThreatScorer feed failed: %s", exc)

    async def emit_from_middleware(
        self,
        request: Any,
        event_type: str,
        severity: SecurityEventSeverity = SecurityEventSeverity.MEDIUM,
        details: Optional[dict] = None,
    ) -> None:
        """Convenience wrapper for middleware/router usage."""
        tenant_id = None
        user_id = None
        ip_address = None
        raw_path = None

        try:
            # FastAPI / Starlette request
            raw_path = str(request.url.path)
            ip_address = (
                request.headers.get("x-forwarded-for", "").split(",")[0].strip()
                or getattr(request.client, "host", None)
            )
            tenant_id = request.headers.get("x-tenant-id") or getattr(
                getattr(request, "state", None), "tenant_id", None
            )
            user_id = getattr(
                getattr(request, "state", None), "user_id", None
            )
        except Exception:
            pass

        evt = SecurityEvent(
            event_type=event_type,
            tenant_id=tenant_id,
            user_id=str(user_id) if user_id else None,
            ip_address=ip_address,
            severity=severity,
            details=details or {},
            raw_path=raw_path,
        )
        await self.emit(evt)

    async def _persist(self, event: SecurityEvent) -> None:
        engine = self._get_engine()
        if engine is None:
            return
        try:
            from sqlalchemy import text  # type: ignore
            insert_sql = text("""
                INSERT INTO security_events
                    (event_type, tenant_id, user_id, ip_address,
                     severity, timestamp, details_json, mitre_tactic, raw_path)
                VALUES
                    (:event_type, :tenant_id, :user_id, :ip_address,
                     :severity, :timestamp, :details_json, :mitre_tactic, :raw_path)
            """)
            async with engine.begin() as conn:
                await conn.execute(insert_sql, {
                    "event_type":   event.event_type,
                    "tenant_id":    event.tenant_id,
                    "user_id":      event.user_id,
                    "ip_address":   event.ip_address,
                    "severity":     event.severity.value,
                    "timestamp":    event.timestamp,
                    "details_json": json.dumps(event.details),
                    "mitre_tactic": event.mitre_tactic,
                    "raw_path":     event.raw_path,
                })
        except Exception as exc:
            logger.warning("SecurityEvent persist failed: %s", exc)


# ── Singleton ──────────────────────────────────────────────────────────────
_pipeline_instance: Optional[SecurityEventPipeline] = None


def get_pipeline() -> SecurityEventPipeline:
    global _pipeline_instance
    if _pipeline_instance is None:
        _pipeline_instance = SecurityEventPipeline()
    return _pipeline_instance
