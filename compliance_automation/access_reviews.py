"""
compliance_automation.access_reviews
====================================
User Access Review (UAR) Automator.

Enforces periodic recertification of user access to critical systems and tools.
Automatically revokes privileges if reviews are missed or denied.
"""
from __future__ import annotations

import time
import logging
import threading
from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional


logger = logging.getLogger("compliance_uar")


class ReviewState(str, Enum):
    PENDING   = "pending"
    APPROVED  = "approved"
    DENIED    = "denied"
    EXPIRED   = "expired"


@dataclass
class AccessEntitlement:
    id: str
    user_id: str
    tool_name: str
    granted_at: float
    last_reviewed_at: float


@dataclass
class AccessReviewCampaign:
    id: str
    manager_id: str
    entitlement_id: str
    state: ReviewState
    created_at: float
    deadline_at: float


class UARAutomator:
    """Manages the generation and processing of User Access Reviews."""

    def __init__(self):
        self._lock = threading.RLock()
        self._entitlements: Dict[str, AccessEntitlement] = {}
        self._campaigns: Dict[str, AccessReviewCampaign] = {}
        self.review_period_days = 90  # Recertify every 90 days

    def register_entitlement(self, user_id: str, tool_name: str) -> str:
        with self._lock:
            ent_id = f"ENT-{user_id}-{tool_name}"
            self._entitlements[ent_id] = AccessEntitlement(
                id=ent_id, user_id=user_id, tool_name=tool_name,
                granted_at=time.time(), last_reviewed_at=time.time()
            )
            return ent_id

    def generate_campaigns(self) -> int:
        """Scan entitlements and generate pending reviews for any that are stale."""
        now = time.time()
        stale_threshold = now - (self.review_period_days * 24 * 3600)
        campaigns_created = 0
        
        with self._lock:
            for ent in self._entitlements.values():
                if ent.last_reviewed_at < stale_threshold:
                    # Check if a pending campaign already exists
                    existing = [c for c in self._campaigns.values() 
                                if c.entitlement_id == ent.id and c.state == ReviewState.PENDING]
                    if not existing:
                        camp_id = f"UAR-{int(now)}-{ent.id}"
                        # In reality, lookup manager from HRIS. Here we mock it.
                        manager_id = "mgr_01" 
                        self._campaigns[camp_id] = AccessReviewCampaign(
                            id=camp_id, manager_id=manager_id, entitlement_id=ent.id,
                            state=ReviewState.PENDING, created_at=now,
                            deadline_at=now + (7 * 24 * 3600) # 7 days to review
                        )
                        campaigns_created += 1
                        logger.info(f"Generated UAR Campaign {camp_id} for {ent.user_id} -> {ent.tool_name}")
                        
        return campaigns_created

    def process_review(self, campaign_id: str, approved: bool) -> None:
        """Manager explicitly approves or denies a review."""
        with self._lock:
            if campaign_id not in self._campaigns:
                raise ValueError("Campaign not found")
                
            camp = self._campaigns[campaign_id]
            if camp.state != ReviewState.PENDING:
                raise ValueError("Campaign is not pending")
                
            if approved:
                camp.state = ReviewState.APPROVED
                if camp.entitlement_id in self._entitlements:
                    self._entitlements[camp.entitlement_id].last_reviewed_at = time.time()
                logger.info(f"UAR {campaign_id} APPROVED.")
            else:
                camp.state = ReviewState.DENIED
                self._revoke_access(camp.entitlement_id)

    def enforce_deadlines(self) -> int:
        """Auto-expire missed reviews and revoke access (fail-secure)."""
        now = time.time()
        expired_count = 0
        
        with self._lock:
            for camp in list(self._campaigns.values()):
                if camp.state == ReviewState.PENDING and now > camp.deadline_at:
                    camp.state = ReviewState.EXPIRED
                    logger.warning(f"UAR {camp.id} EXPIRED. Auto-revoking access.")
                    self._revoke_access(camp.entitlement_id)
                    expired_count += 1
                    
        return expired_count

    def _revoke_access(self, entitlement_id: str) -> None:
        """Revokes the entitlement."""
        if entitlement_id in self._entitlements:
            ent = self._entitlements[entitlement_id]
            logger.error(f"REVOKING ACCESS: User {ent.user_id} lost access to {ent.tool_name}")
            del self._entitlements[entitlement_id]
            # Here we would call the actual IAM/RBAC engine to remove permissions


# Module-level singleton
uar_automator = UARAutomator()
