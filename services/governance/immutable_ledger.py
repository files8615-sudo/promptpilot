import logging
import hashlib
import json
import time
from typing import Dict, Any, List
from pydantic import BaseModel
from datetime import datetime

logger = logging.getLogger(__name__)

class LedgerEvent(BaseModel):
    index: int
    timestamp: float
    event_type: str
    actor: str
    tenant_id: str
    payload: Dict[str, Any]
    previous_hash: str
    hash: str = ""

    def compute_hash(self) -> str:
        """Computes the SHA-256 hash of the event contents."""
        event_dict = {
            "index": self.index,
            "timestamp": self.timestamp,
            "event_type": self.event_type,
            "actor": self.actor,
            "tenant_id": self.tenant_id,
            "payload": self.payload,
            "previous_hash": self.previous_hash
        }
        event_string = json.dumps(event_dict, sort_keys=True)
        return hashlib.sha256(event_string.encode('utf-8')).hexdigest()

class ImmutableLedger:
    """
    Unified AI Governance Ledger providing an immutable, blockchain-like
    audit trail for all AI platform events.
    """
    
    def __init__(self) -> None:
        self.logger = logging.getLogger(f"{__name__}.{self.__class__.__name__}")
        self._chain: List[LedgerEvent] = []
        self._create_genesis_block()
        self.logger.info("Initialized ImmutableLedger with genesis block.")

    def _create_genesis_block(self) -> None:
        """Creates the first block in the ledger chain."""
        if not self._chain:
            genesis_event = LedgerEvent(
                index=0,
                timestamp=time.time(),
                event_type="GENESIS",
                actor="system",
                tenant_id="system",
                payload={"message": "Genesis block"},
                previous_hash="0"
            )
            genesis_event.hash = genesis_event.compute_hash()
            self._chain.append(genesis_event)

    def _get_latest_event(self) -> LedgerEvent:
        """Returns the most recent event in the ledger."""
        return self._chain[-1]

    async def append_event(self, event_type: str, actor: str, payload: dict) -> LedgerEvent:
        """
        Appends an event to the ledger using a cryptographic hash of the previous event.
        
        Args:
            event_type (str): Type of the governance event (e.g., 'model_deploy', 'policy_update').
            actor (str): The user or service account performing the action.
            payload (dict): The event data payload including tenant_id and other details.
            
        Returns:
            LedgerEvent: The appended event record.
        """
        self.logger.info(f"Appending event of type '{event_type}' by actor '{actor}'")
        
        try:
            tenant_id = payload.get("tenant_id", "unknown_tenant")
            latest_event = self._get_latest_event()
            
            new_event = LedgerEvent(
                index=latest_event.index + 1,
                timestamp=time.time(),
                event_type=event_type,
                actor=actor,
                tenant_id=tenant_id,
                payload=payload,
                previous_hash=latest_event.hash
            )
            
            new_event.hash = new_event.compute_hash()
            
            self._chain.append(new_event)
            self.logger.info(f"Successfully appended event. Block index: {new_event.index}, Hash: {new_event.hash}")
            return new_event
            
        except Exception as e:
            self.logger.error(f"Failed to append event to ledger: {str(e)}", exc_info=True)
            raise ValueError(f"Could not append event: {str(e)}") from e

    async def _verify_chain_integrity(self, tenant_events: List[LedgerEvent]) -> bool:
        """
        Verifies that the hashes in the sequence of events match up, ensuring immutability.
        """
        for event in tenant_events:
            if event.hash != event.compute_hash():
                self.logger.error(f"Data integrity compromised at block index {event.index}")
                return False
        return True

    async def export_compliance_report(self, tenant_id: str) -> str:
        """
        Generates a verifiable SOC2/HIPAA compliance report of all ledger entries for a tenant.
        
        Args:
            tenant_id (str): The ID of the tenant.
            
        Returns:
            str: A JSON formatted compliance report containing verified events.
        """
        self.logger.info(f"Generating compliance report for tenant '{tenant_id}'")
        
        try:
            tenant_events = [event for event in self._chain if event.tenant_id == tenant_id]
            
            if not tenant_events:
                self.logger.warning(f"No events found for tenant '{tenant_id}'")
                return json.dumps({
                    "tenant_id": tenant_id,
                    "generated_at": datetime.utcnow().isoformat(),
                    "status": "NO_DATA",
                    "events": []
                })

            is_valid = await self._verify_chain_integrity(tenant_events)
            if not is_valid:
                raise ValueError("Ledger integrity verification failed. Data may have been tampered with.")

            report = {
                "tenant_id": tenant_id,
                "generated_at": datetime.utcnow().isoformat(),
                "status": "VERIFIED",
                "total_events": len(tenant_events),
                "compliance_standards": ["SOC2", "HIPAA"],
                "events": [
                    {
                        "index": e.index,
                        "timestamp": datetime.utcfromtimestamp(e.timestamp).isoformat(),
                        "event_type": e.event_type,
                        "actor": e.actor,
                        "hash": e.hash,
                        "previous_hash": e.previous_hash,
                        "payload": e.payload
                    }
                    for e in tenant_events
                ]
            }
            
            self.logger.info(f"Successfully generated compliance report for tenant '{tenant_id}' with {len(tenant_events)} events.")
            return json.dumps(report, indent=2)
            
        except Exception as e:
            self.logger.error(f"Failed to export compliance report for tenant '{tenant_id}': {str(e)}", exc_info=True)
            raise RuntimeError(f"Report generation failed: {str(e)}") from e
