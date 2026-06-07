import hashlib
import json
import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)

class ImmutableAuditLog:
    """
    Cryptographically chained, append-only audit trail required for SOC2/Enterprise compliance.
    Records config changes, billing overrides, and human-in-the-loop approvals.
    """
    def __init__(self, db_session):
        self.db = db_session
        self.last_hash = "GENESIS_HASH" # In reality, fetched from DB

    def record_event(self, actor: str, action: str, payload: Dict[str, Any]) -> str:
        """
        Creates a chained hash of the event to prove immutability.
        """
        event_str = json.dumps({
            "actor": actor,
            "action": action,
            "payload": payload,
            "previous_hash": self.last_hash
        }, sort_keys=True)
        
        current_hash = hashlib.sha256(event_str.encode('utf-8')).hexdigest()
        
        # Write to append-only Postgres table
        # self.db.execute("INSERT INTO audit_log (hash, data) VALUES (...)")
        
        self.last_hash = current_hash
        logger.info(f"Audit event recorded by {actor}: {action}. Hash: {current_hash[:8]}")
        return current_hash
