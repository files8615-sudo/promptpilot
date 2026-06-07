"""
compliance_automation.gdpr_retention
====================================
GDPR Data Retention and Lifecycle Management.

Automates Article 5 (Storage Limitation) and Article 17 (Right to Erasure) workflows.
Enforces TTLs (Time-To-Live) on records and handles physical deletion vs. tokenization.
"""
from __future__ import annotations

import time
import logging
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional


logger = logging.getLogger("compliance_gdpr")


class DataClass(str, Enum):
    AI_CHAT_LOGS       = "ai_chat_logs"       # Retain 30 days
    SYSTEM_TELEMETRY   = "system_telemetry"   # Retain 90 days
    FINANCIAL_RECORDS  = "financial_records"  # Retain 7 years
    USER_PII           = "user_pii"           # Retain until account deletion


class PurgeStrategy(str, Enum):
    HARD_DELETE  = "hard_delete"  # Physical DROP/DELETE
    ANONYMIZE    = "anonymize"    # Cryptographic tokenization of PII


@dataclass
class RetentionPolicy:
    data_class: DataClass
    ttl_seconds: int
    strategy: PurgeStrategy


# ─────────────────────────────────────────────
# Default Retention Policies
# ─────────────────────────────────────────────

RETENTION_POLICIES = {
    DataClass.AI_CHAT_LOGS: RetentionPolicy(DataClass.AI_CHAT_LOGS, 30*24*3600, PurgeStrategy.ANONYMIZE),
    DataClass.SYSTEM_TELEMETRY: RetentionPolicy(DataClass.SYSTEM_TELEMETRY, 90*24*3600, PurgeStrategy.HARD_DELETE),
    DataClass.FINANCIAL_RECORDS: RetentionPolicy(DataClass.FINANCIAL_RECORDS, 7*365*24*3600, PurgeStrategy.HARD_DELETE),
    DataClass.USER_PII: RetentionPolicy(DataClass.USER_PII, 0, PurgeStrategy.HARD_DELETE), # Indefinite until manual request
}


@dataclass
class DataRecord:
    id: str
    data_class: DataClass
    created_at: float
    user_id: str
    content: str
    is_purged: bool = False


class GDPRLifecycleEngine:
    """Manages the retention lifecycle of platform data."""

    def __init__(self):
        self._lock = threading.RLock()
        # Mock database of records
        self._records: Dict[str, DataRecord] = {}

    def insert_record(self, data_class: DataClass, user_id: str, content: str) -> str:
        record_id = f"REC-{int(time.time()*1000)}"
        with self._lock:
            self._records[record_id] = DataRecord(
                id=record_id, data_class=data_class, 
                created_at=time.time(), user_id=user_id, content=content
            )
        return record_id

    def process_erasure_request(self, user_id: str) -> int:
        """Handle GDPR Article 17 (Right to Erasure) for a specific user."""
        purged_count = 0
        with self._lock:
            for rec in self._records.values():
                if rec.user_id == user_id and not rec.is_purged:
                    # Erasure requests mandate hard deletion for PII, even if policy says anonymize
                    rec.content = "[DELETED_VIA_DSAR]"
                    rec.is_purged = True
                    purged_count += 1
                    
        if purged_count > 0:
            logger.warning(f"GDPR Right to Erasure processed for User {user_id}. {purged_count} records purged.")
        return purged_count

    def run_retention_sweep(self) -> int:
        """Scheduled job to purge expired records based on Article 5."""
        now = time.time()
        purged_count = 0
        
        with self._lock:
            for rec in self._records.values():
                if rec.is_purged:
                    continue
                    
                policy = RETENTION_POLICIES.get(rec.data_class)
                if not policy or policy.ttl_seconds == 0:
                    continue # No TTL (e.g. USER_PII)
                    
                expiry_time = rec.created_at + policy.ttl_seconds
                if now >= expiry_time:
                    if policy.strategy == PurgeStrategy.ANONYMIZE:
                        rec.content = "[ANONYMIZED_CONTENT]"
                        rec.user_id = "[REDACTED]"
                    elif policy.strategy == PurgeStrategy.HARD_DELETE:
                        rec.content = ""
                        rec.user_id = ""
                        
                    rec.is_purged = True
                    purged_count += 1
                    logger.info(f"Purged expired record {rec.id} ({policy.strategy.value})")
                    
        return purged_count


# Module-level singleton
gdpr_engine = GDPRLifecycleEngine()
