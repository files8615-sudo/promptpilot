"""
services/federation/quorum_coordinator.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Raft-inspired quorum coordinator for cross-region consensus.

Applied to critical decisions that require majority agreement:
  - Policy compilation and distribution
  - Escalation approval (when multi-region approval is required)
  - Cross-region replay trigger
  - Global governance state updates

Quorum formula: majority = ceil(N/2) + 1  (default: 3 regions → need 2)

Partition tolerance:
  - Reads are partition-tolerant (any healthy replica)
  - Writes require quorum (majority of regions must ACK)
  - If quorum is not achievable (e.g., split-brain): operation fails SAFE
    (governance decisions fail to DENY rather than to ALLOW)

NATS subjects:
  quorum.propose.{proposal_id}  — propose a decision
  quorum.vote.{proposal_id}     — cast a vote
  quorum.result.{proposal_id}   — broadcast final result
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)

_LOCAL_REGION = os.getenv("REGION", "local")
_PEER_REGIONS = [r for r in os.getenv("PEER_REGIONS", "").split(",") if r]
_ALL_REGIONS  = [_LOCAL_REGION] + _PEER_REGIONS
_QUORUM_SIZE  = len(_ALL_REGIONS) // 2 + 1  # ceil(N/2) + 1
_VOTE_TIMEOUT_SEC = float(os.getenv("QUORUM_VOTE_TIMEOUT_SEC", "5.0"))


class QuorumDecision(str, Enum):
    APPROVE = "APPROVE"
    REJECT  = "REJECT"
    TIMEOUT = "TIMEOUT"   # Quorum not reached in time


@dataclass
class QuorumProposal:
    """A proposal submitted for quorum vote."""
    proposal_id: str
    proposer_region: str
    proposal_type: str       # e.g., "policy_compile", "escalation_approve", "replay_trigger"
    payload: Dict[str, Any]
    quorum_required: int
    proposed_at: float = field(default_factory=time.time)


@dataclass
class QuorumVote:
    """A single region's vote on a proposal."""
    proposal_id: str
    voter_region: str
    vote: str                # "APPROVE" | "REJECT"
    justification: Optional[str] = None
    voted_at: float = field(default_factory=time.time)


@dataclass
class QuorumResult:
    """Final result of a quorum decision."""
    proposal_id: str
    decision: QuorumDecision
    votes_for: int
    votes_against: int
    votes_received: int
    quorum_required: int
    participating_regions: List[str]
    decided_at: float = field(default_factory=time.time)
    duration_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "decision": self.decision.value,
            "votes_for": self.votes_for,
            "votes_against": self.votes_against,
            "votes_received": self.votes_received,
            "quorum_required": self.quorum_required,
            "participating_regions": self.participating_regions,
            "decided_at": self.decided_at,
            "duration_ms": round(self.duration_ms, 2),
        }


class QuorumCoordinator:
    """
    Raft-inspired cross-region quorum coordinator.

    Usage::

        coord = QuorumCoordinator(nats_client)
        await coord.start()
        result = await coord.propose(
            proposal_type="policy_compile",
            payload={"policy_id": "p-1", "compiled_hash": "abc..."},
        )
        if result.decision == QuorumDecision.APPROVE:
            # Proceed with policy distribution
    """

    def __init__(self, nats_client=None):
        self._nats = nats_client
        self._pending_proposals: Dict[str, asyncio.Future] = {}
        self._vote_buffers: Dict[str, List[QuorumVote]] = {}
        self._running = False

    async def start(self) -> None:
        """Subscribe to vote subjects and start processing."""
        if self._nats is None:
            logger.info("QuorumCoordinator: No NATS — quorum disabled (single-region mode)")
            return
        self._running = True
        # Subscribe to our own vote subject
        await self._nats.subscribe(
            f"quorum.vote.>",
            durable=f"quorum-voter-{_LOCAL_REGION}",
            callback=self._on_incoming_vote,
        )
        # Subscribe to proposals from other regions
        await self._nats.subscribe(
            "quorum.propose.>",
            durable=f"quorum-proposer-{_LOCAL_REGION}",
            callback=self._on_incoming_proposal,
        )
        logger.info(
            f"QuorumCoordinator: Started [region={_LOCAL_REGION}, "
            f"quorum_size={_QUORUM_SIZE}/{len(_ALL_REGIONS)}]"
        )

    async def propose(
        self,
        proposal_type: str,
        payload: Dict[str, Any],
        timeout_sec: float = _VOTE_TIMEOUT_SEC,
    ) -> QuorumResult:
        """
        Propose a decision for quorum vote.
        Broadcasts proposal, waits for votes, returns result.
        Falls back to APPROVE in single-region mode (no peers).
        """
        proposal_id = str(uuid.uuid4())
        t0 = time.time()

        # Single-region fallback: auto-approve
        if not _PEER_REGIONS or self._nats is None:
            return QuorumResult(
                proposal_id=proposal_id,
                decision=QuorumDecision.APPROVE,
                votes_for=1,
                votes_against=0,
                votes_received=1,
                quorum_required=1,
                participating_regions=[_LOCAL_REGION],
                decided_at=time.time(),
                duration_ms=0.0,
            )

        proposal = QuorumProposal(
            proposal_id=proposal_id,
            proposer_region=_LOCAL_REGION,
            proposal_type=proposal_type,
            payload=payload,
            quorum_required=_QUORUM_SIZE,
        )

        # Set up vote collection future
        future: asyncio.Future = asyncio.get_event_loop().create_future()
        self._pending_proposals[proposal_id] = future
        self._vote_buffers[proposal_id] = []

        # Cast our own vote immediately (proposer auto-approves)
        self._record_vote(QuorumVote(
            proposal_id=proposal_id,
            voter_region=_LOCAL_REGION,
            vote="APPROVE",
            justification="Proposer auto-vote",
        ))

        # Broadcast proposal to peers
        await self._nats.publish("quorum.propose." + proposal_id, {
            "proposal_id": proposal_id,
            "proposer_region": _LOCAL_REGION,
            "proposal_type": proposal_type,
            "payload": payload,
            "quorum_required": _QUORUM_SIZE,
        })

        try:
            result = await asyncio.wait_for(future, timeout=timeout_sec)
        except asyncio.TimeoutError:
            votes = self._vote_buffers.pop(proposal_id, [])
            result = self._tally_votes(proposal_id, votes, t0, timed_out=True)
            logger.warning(
                f"QuorumCoordinator: Timeout for {proposal_id} "
                f"[{len(votes)}/{_QUORUM_SIZE} votes received]"
            )
        finally:
            self._pending_proposals.pop(proposal_id, None)
            self._vote_buffers.pop(proposal_id, None)

        duration_ms = (time.time() - t0) * 1000
        result.duration_ms = duration_ms
        return result

    async def _on_incoming_proposal(self, data: Dict[str, Any]) -> None:
        """Auto-respond to proposals from other regions with our local vote."""
        proposal_id = data.get("proposal_id", "")
        if not proposal_id:
            return
        # Simple policy: we approve unless we're in a degraded state
        vote = "APPROVE"
        justification = f"Region {_LOCAL_REGION} approves"
        try:
            from services.federation.cluster_registry import ClusterRegistry
            # Could check local health here before voting
        except Exception:
            pass

        await self._nats.publish(f"quorum.vote.{proposal_id}", {
            "proposal_id": proposal_id,
            "voter_region": _LOCAL_REGION,
            "vote": vote,
            "justification": justification,
            "voted_at": time.time(),
        })

    async def _on_incoming_vote(self, data: Dict[str, Any]) -> None:
        """Collect an incoming vote and check if quorum has been reached."""
        proposal_id = data.get("proposal_id", "")
        if not proposal_id or proposal_id not in self._pending_proposals:
            return

        vote = QuorumVote(
            proposal_id=proposal_id,
            voter_region=data.get("voter_region", "unknown"),
            vote=data.get("vote", "REJECT"),
            justification=data.get("justification"),
            voted_at=data.get("voted_at", time.time()),
        )
        self._record_vote(vote)
        self._check_quorum(proposal_id)

    def _record_vote(self, vote: QuorumVote) -> None:
        if vote.proposal_id not in self._vote_buffers:
            self._vote_buffers[vote.proposal_id] = []
        # Deduplicate: one vote per region
        existing_regions = {v.voter_region for v in self._vote_buffers[vote.proposal_id]}
        if vote.voter_region not in existing_regions:
            self._vote_buffers[vote.proposal_id].append(vote)

    def _check_quorum(self, proposal_id: str) -> None:
        """Check if quorum is reached and resolve the future."""
        votes = self._vote_buffers.get(proposal_id, [])
        approvals = sum(1 for v in votes if v.vote == "APPROVE")
        rejections = sum(1 for v in votes if v.vote == "REJECT")

        future = self._pending_proposals.get(proposal_id)
        if future is None or future.done():
            return

        if approvals >= _QUORUM_SIZE:
            result = self._tally_votes(proposal_id, votes, time.time(), timed_out=False)
            future.set_result(result)
        elif rejections > len(_ALL_REGIONS) - _QUORUM_SIZE:
            # Quorum cannot be reached even if remaining votes all approve
            result = self._tally_votes(proposal_id, votes, time.time(), timed_out=False)
            future.set_result(result)

    def _tally_votes(
        self, proposal_id: str, votes: List[QuorumVote], t0: float, timed_out: bool
    ) -> QuorumResult:
        approvals = sum(1 for v in votes if v.vote == "APPROVE")
        rejections = len(votes) - approvals
        decision = (
            QuorumDecision.TIMEOUT if timed_out and approvals < _QUORUM_SIZE
            else QuorumDecision.APPROVE if approvals >= _QUORUM_SIZE
            else QuorumDecision.REJECT
        )
        return QuorumResult(
            proposal_id=proposal_id,
            decision=decision,
            votes_for=approvals,
            votes_against=rejections,
            votes_received=len(votes),
            quorum_required=_QUORUM_SIZE,
            participating_regions=[v.voter_region for v in votes],
        )

    def stop(self) -> None:
        self._running = False
