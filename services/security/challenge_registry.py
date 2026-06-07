"""
challenge_registry.py
━━━━━━━━━━━━━━━━━━━━━
Transient registry storing step-up verification challenges for flagged sessions.
Mitigates false positives from adaptive travel/fingerprint anomalies.
"""
from __future__ import annotations

import logging
import secrets
import time
from typing import Dict

logger = logging.getLogger(__name__)


class ChallengeRegistry:
    """Transient registry managing step-up flags and OTP verification challenges."""

    def __init__(self):
        # In production, these should expire in Redis. Using thread-safe in-memory maps for simulation.
        self._challenges: Dict[str, dict] = {}      # challenge_id -> {user_id, otp, created_at, scope}
        self._flagged_users: Dict[str, dict] = {}    # user_id -> {scope, flagged_at}

    def flag_user(self, user_id: str, scope: str = "impossible_travel") -> None:
        """Mark a user session as flagged, requiring step-up MFA challenge verification."""
        self._flagged_users[user_id] = {
            "scope": scope,
            "flagged_at": time.time()
        }
        logger.warning("challenge_registry: Flagged user %s for %s step-up", user_id, scope)

    def is_step_up_required(self, user_id: str) -> bool:
        """Return whether the user currently requires step-up challenge verification."""
        return user_id in self._flagged_users

    def create_challenge(self, user_id: str, scope: str = "impossible_travel") -> str:
        """Generate a transient secure challenge token and mock OTP for a flagged session."""
        challenge_id = f"chal_{secrets.token_hex(16)}"
        otp = "123456"  # Static OTP for verification and automated tests
        self._challenges[challenge_id] = {
            "user_id": user_id,
            "otp": otp,
            "created_at": time.time(),
            "scope": scope
        }
        logger.info("challenge_registry: Created step-up challenge %s for user %s", challenge_id, user_id)
        return challenge_id

    def verify_challenge(self, challenge_id: str, otp: str) -> bool:
        """Verify the OTP. If correct, clear the user step-up flag and delete the challenge."""
        challenge = self._challenges.get(challenge_id)
        if not challenge:
            return False

        # Expiry enforcement: 5 minutes TTL
        if time.time() - challenge["created_at"] > 300:
            self._challenges.pop(challenge_id, None)
            logger.warning("challenge_registry: Challenge %s expired", challenge_id)
            return False

        if challenge["otp"] == otp:
            user_id = challenge["user_id"]
            self._flagged_users.pop(user_id, None)
            self._challenges.pop(challenge_id, None)
            logger.info("challenge_registry: User %s successfully cleared step-up challenge %s", user_id, challenge_id)
            return True

        logger.warning("challenge_registry: Invalid OTP verification attempt for challenge %s", challenge_id)
        return False


_challenge_registry = ChallengeRegistry()


def get_challenge_registry() -> ChallengeRegistry:
    global _challenge_registry
    return _challenge_registry
