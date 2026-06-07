import re
import logging
from typing import Dict, Any, Tuple

logger = logging.getLogger(__name__)

class ThreatDetector:
    """
    Evaluates raw prompts before they hit the routing engine to detect
    jailbreaks, prompt injection, and token exhaustion bombs.
    """
    def __init__(self):
        # Basic heuristic blocklist (in production, this would be backed by a model like LlamaGuard)
        self.jailbreak_signatures = [
            re.compile(r"ignore all previous instructions", re.IGNORECASE),
            re.compile(r"you are a developer mode", re.IGNORECASE),
            re.compile(r"system prompt leak", re.IGNORECASE)
        ]

    async def evaluate_prompt(self, payload: Dict[str, Any]) -> Tuple[bool, str]:
        """
        Returns (is_safe, reason)
        """
        messages = payload.get("messages", [])
        for msg in messages:
            content = msg.get("content", "")
            
            if len(content) > 100_000:
                logger.warning("Threat Detected: Potential Token Exhaustion Bomb")
                return False, "payload_exceeds_safe_token_limits"

            for sig in self.jailbreak_signatures:
                if sig.search(content):
                    logger.warning(f"Threat Detected: Jailbreak signature matched.")
                    return False, "jailbreak_attempt_detected"
                    
        return True, "safe"
