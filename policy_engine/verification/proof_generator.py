"""
policy_engine/verification/proof_generator.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Machine-readable governance proof generator.

Every governance evaluation produces a cryptographically signed proof
attestation in JSON-LD format. Proofs are stored in Redis with 90-day
retention for compliance audit trails.

Proof format:
  GovernanceProof (JSON-LD):
    @type: GovernanceProof
    policy_ids[]: policies evaluated
    evaluated_invariants[]: invariant check results
    outcome: ALLOW | DENY
    outcome_hash: SHA-256 of (workflow_id + outcome + timestamp)
    verification_timestamp: ISO-8601
    verifier_signature: HMAC-SHA256(proof_body, signing_key)

Usage::

    gen = ProofGenerator(signing_key=b"...")
    proof = gen.generate(
        workflow_id="wf-1",
        policy_ids=["p1","p2"],
        invariant_results=[...],
        outcome="ALLOW",
    )
    await gen.persist(proof, redis_client)
    is_valid = gen.verify(proof)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_PROOF_TTL_SEC = 60 * 60 * 24 * 90   # 90 days
_PROOF_KEY_PREFIX = "governance:proof:"
_SIGNING_KEY = os.getenv("GOVERNANCE_SIGNING_KEY", "dev-signing-key-change-in-production").encode()


@dataclass
class GovernanceProof:
    """
    Machine-readable governance proof attestation.
    Conforms to a JSON-LD-inspired schema for interoperability.
    """
    proof_id: str
    context: str = "https://ai-runtime.platform/governance/proof/v1"
    proof_type: str = "GovernanceProof"
    workflow_id: str = ""
    tenant_id: str = ""
    policy_ids: List[str] = field(default_factory=list)
    evaluated_invariants: List[str] = field(default_factory=list)
    invariant_results: List[Dict[str, Any]] = field(default_factory=list)
    outcome: str = ""              # "ALLOW" | "DENY"
    outcome_hash: str = ""         # SHA-256 of canonical proof body
    verification_timestamp: str = ""
    verifier_signature: str = ""   # HMAC-SHA256 of proof body
    analysis_duration_ms: float = 0.0
    proof_version: str = "1.0"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "@context": self.context,
            "@type": self.proof_type,
            "proof_id": self.proof_id,
            "workflow_id": self.workflow_id,
            "tenant_id": self.tenant_id,
            "policy_ids": self.policy_ids,
            "evaluated_invariants": self.evaluated_invariants,
            "invariant_results": self.invariant_results,
            "outcome": self.outcome,
            "outcome_hash": self.outcome_hash,
            "verification_timestamp": self.verification_timestamp,
            "verifier_signature": self.verifier_signature,
            "analysis_duration_ms": self.analysis_duration_ms,
            "proof_version": self.proof_version,
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GovernanceProof":
        return cls(
            proof_id=d.get("proof_id", ""),
            workflow_id=d.get("workflow_id", ""),
            tenant_id=d.get("tenant_id", ""),
            policy_ids=d.get("policy_ids", []),
            evaluated_invariants=d.get("evaluated_invariants", []),
            invariant_results=d.get("invariant_results", []),
            outcome=d.get("outcome", ""),
            outcome_hash=d.get("outcome_hash", ""),
            verification_timestamp=d.get("verification_timestamp", ""),
            verifier_signature=d.get("verifier_signature", ""),
            analysis_duration_ms=d.get("analysis_duration_ms", 0.0),
            proof_version=d.get("proof_version", "1.0"),
        )


class ProofGenerator:
    """
    Generates, signs, verifies, and persists governance proofs.

    Usage::

        gen = ProofGenerator()
        proof = gen.generate(
            workflow_id="wf-1",
            tenant_id="t-abc",
            policy_ids=["policy-a", "policy-b"],
            invariant_results=[{"invariant_id": "I1_ISOLATION", "satisfied": True}],
            outcome="ALLOW",
            analysis_duration_ms=1.23,
        )
        assert gen.verify(proof)
        await gen.persist(proof, redis_client)
    """

    def __init__(self, signing_key: bytes = _SIGNING_KEY):
        self._signing_key = signing_key

    def generate(
        self,
        workflow_id: str,
        tenant_id: str,
        policy_ids: List[str],
        invariant_results: List[Dict[str, Any]],
        outcome: str,
        analysis_duration_ms: float = 0.0,
    ) -> GovernanceProof:
        """Generate a signed governance proof."""
        import datetime

        proof_id = str(uuid.uuid4())
        timestamp = datetime.datetime.utcnow().isoformat() + "Z"

        evaluated_invariants = [
            r.get("invariant_id", "") for r in invariant_results
        ]

        # Canonical body for hashing and signing
        body = self._canonical_body(
            workflow_id=workflow_id,
            tenant_id=tenant_id,
            policy_ids=policy_ids,
            outcome=outcome,
            timestamp=timestamp,
        )
        outcome_hash = hashlib.sha256(body.encode()).hexdigest()
        signature = self._sign(body)

        proof = GovernanceProof(
            proof_id=proof_id,
            workflow_id=workflow_id,
            tenant_id=tenant_id,
            policy_ids=policy_ids,
            evaluated_invariants=evaluated_invariants,
            invariant_results=invariant_results,
            outcome=outcome,
            outcome_hash=outcome_hash,
            verification_timestamp=timestamp,
            verifier_signature=signature,
            analysis_duration_ms=analysis_duration_ms,
        )
        logger.debug(f"ProofGenerator: Generated proof {proof_id} [outcome={outcome}]")
        return proof

    def verify(self, proof: GovernanceProof) -> bool:
        """
        Verify the integrity of a governance proof.
        Returns True if the proof body matches its claimed signature.
        """
        body = self._canonical_body(
            workflow_id=proof.workflow_id,
            tenant_id=proof.tenant_id,
            policy_ids=proof.policy_ids,
            outcome=proof.outcome,
            timestamp=proof.verification_timestamp,
        )
        # Verify outcome hash
        expected_hash = hashlib.sha256(body.encode()).hexdigest()
        if expected_hash != proof.outcome_hash:
            logger.warning(f"ProofGenerator: Hash mismatch for proof {proof.proof_id}")
            return False

        # Verify HMAC signature
        expected_sig = self._sign(body)
        if not hmac.compare_digest(expected_sig, proof.verifier_signature):
            logger.warning(f"ProofGenerator: Signature mismatch for proof {proof.proof_id}")
            return False

        return True

    async def persist(self, proof: GovernanceProof, redis_client=None) -> bool:
        """Store a proof in Redis with 90-day TTL."""
        if redis_client is None:
            return False
        try:
            key = f"{_PROOF_KEY_PREFIX}{proof.proof_id}"
            await redis_client.setex(key, _PROOF_TTL_SEC, proof.to_json())
            # Also index by workflow_id for fast lookup
            await redis_client.lpush(
                f"{_PROOF_KEY_PREFIX}by_workflow:{proof.workflow_id}",
                proof.proof_id,
            )
            await redis_client.expire(
                f"{_PROOF_KEY_PREFIX}by_workflow:{proof.workflow_id}", _PROOF_TTL_SEC
            )
            return True
        except Exception as exc:
            logger.error(f"ProofGenerator.persist failed: {exc}")
            return False

    async def get_proof(
        self, proof_id: str, redis_client=None
    ) -> Optional[GovernanceProof]:
        """Retrieve a proof by ID."""
        if redis_client is None:
            return None
        try:
            raw = await redis_client.get(f"{_PROOF_KEY_PREFIX}{proof_id}")
            if not raw:
                return None
            return GovernanceProof.from_dict(json.loads(raw))
        except Exception as exc:
            logger.error(f"ProofGenerator.get_proof failed: {exc}")
            return None

    async def get_proofs_for_workflow(
        self, workflow_id: str, redis_client=None, limit: int = 10
    ) -> List[GovernanceProof]:
        """Get all proofs for a workflow (most recent first)."""
        if redis_client is None:
            return []
        try:
            proof_ids = await redis_client.lrange(
                f"{_PROOF_KEY_PREFIX}by_workflow:{workflow_id}", 0, limit - 1
            )
            proofs = []
            for pid in proof_ids:
                proof = await self.get_proof(pid, redis_client)
                if proof:
                    proofs.append(proof)
            return proofs
        except Exception as exc:
            logger.error(f"ProofGenerator.get_proofs_for_workflow failed: {exc}")
            return []

    @staticmethod
    def _canonical_body(
        workflow_id: str,
        tenant_id: str,
        policy_ids: List[str],
        outcome: str,
        timestamp: str,
    ) -> str:
        """Produce a deterministic canonical string for signing."""
        return json.dumps({
            "workflow_id": workflow_id,
            "tenant_id": tenant_id,
            "policy_ids": sorted(policy_ids),
            "outcome": outcome,
            "timestamp": timestamp,
        }, sort_keys=True, separators=(",", ":"))

    def _sign(self, body: str) -> str:
        """Compute HMAC-SHA256 signature of the canonical body."""
        return hmac.new(
            self._signing_key, body.encode(), hashlib.sha256
        ).hexdigest()
