"""
compliance_automation.policy_lifecycle
======================================
Internal Security Policy Lifecycle Workflow.

Manages policy state transitions (DRAFT -> REVIEW -> PUBLISHED -> EXPIRED)
and tracks employee/agent attestations.
"""
from __future__ import annotations

import time
import logging
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional


logger = logging.getLogger("compliance_policy")


class PolicyState(str, Enum):
    DRAFT      = "draft"
    REVIEW     = "review"
    PUBLISHED  = "published"
    EXPIRED    = "expired"


@dataclass
class PolicyDocument:
    id: str
    title: str
    version: str
    state: PolicyState
    created_at: float
    published_at: Optional[float] = None
    next_review_at: Optional[float] = None
    content: str = ""
    # Tracks user_id -> timestamp of attestation
    attestations: Dict[str, float] = field(default_factory=dict)


class PolicyLifecycleManager:
    """Manages creation, review, publication, and attestation of security policies."""

    def __init__(self):
        self._lock = threading.RLock()
        self._policies: Dict[str, PolicyDocument] = {}

    def draft_policy(self, id: str, title: str, version: str, content: str) -> PolicyDocument:
        with self._lock:
            doc = PolicyDocument(
                id=id, title=title, version=version, 
                state=PolicyState.DRAFT, created_at=time.time(), content=content
            )
            self._policies[id] = doc
            logger.info(f"Policy drafted: {id} v{version}")
            return doc

    def submit_for_review(self, id: str) -> None:
        with self._lock:
            if id in self._policies and self._policies[id].state == PolicyState.DRAFT:
                self._policies[id].state = PolicyState.REVIEW
                logger.info(f"Policy submitted for review: {id}")

    def publish_policy(self, id: str, review_cycle_days: int = 365) -> None:
        with self._lock:
            if id in self._policies and self._policies[id].state == PolicyState.REVIEW:
                doc = self._policies[id]
                doc.state = PolicyState.PUBLISHED
                doc.published_at = time.time()
                doc.next_review_at = time.time() + (review_cycle_days * 24 * 3600)
                logger.warning(f"POLICY PUBLISHED: {id} v{doc.version}. Requires attestation.")

    def record_attestation(self, policy_id: str, user_id: str) -> None:
        with self._lock:
            if policy_id in self._policies and self._policies[policy_id].state == PolicyState.PUBLISHED:
                self._policies[policy_id].attestations[user_id] = time.time()
                logger.info(f"Attestation recorded: User {user_id} for Policy {policy_id}")

    def enforce_review_cycles(self) -> int:
        """Scheduled job to expire policies that have missed their annual review."""
        now = time.time()
        expired_count = 0
        with self._lock:
            for doc in self._policies.values():
                if doc.state == PolicyState.PUBLISHED and doc.next_review_at and now > doc.next_review_at:
                    doc.state = PolicyState.EXPIRED
                    expired_count += 1
                    logger.error(f"POLICY EXPIRED: {doc.id} v{doc.version}. Out of compliance.")
        return expired_count


# Module-level singleton
policy_manager = PolicyLifecycleManager()
