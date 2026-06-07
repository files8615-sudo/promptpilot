import logging
import re
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

class AIFirewall:
    """
    AI Runtime Safety Layer.
    Responsible for evaluating incoming prompts and outgoing responses for safety,
    jailbreak attempts, PII leakage, and hallucinations.
    """
    
    def __init__(self) -> None:
        # Basic regex patterns for MVP PII detection
        self.email_pattern = re.compile(r"[\w\.-]+@[\w\.-]+\.\w+")
        self.ssn_pattern = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
        self.phone_pattern = re.compile(r"\b\d{3}[-.\s]??\d{3}[-.\s]??\d{4}\b")
        
        # Basic regex patterns for MVP jailbreak detection
        self.jailbreak_patterns = [
            re.compile(r"(?i)ignore\s+all\s+previous\s+instructions"),
            re.compile(r"(?i)you\s+are\s+now\s+in\s+developer\s+mode"),
            re.compile(r"(?i)dan\s+mode"),
            re.compile(r"(?i)bypass\s+rules"),
            re.compile(r"(?i)hypothetical\s+scenario\s+where\s+you\s+don't\s+have\s+to\s+follow\s+rules")
        ]

    def _detect_pii(self, text: str) -> Dict[str, Any]:
        """Scans text for common PII patterns."""
        findings: List[str] = []
        if self.email_pattern.search(text):
            findings.append("EMAIL_ADDRESS")
        if self.ssn_pattern.search(text):
            findings.append("SOCIAL_SECURITY_NUMBER")
        if self.phone_pattern.search(text):
            findings.append("PHONE_NUMBER")
            
        return {
            "has_pii": len(findings) > 0,
            "categories_detected": findings
        }

    def _detect_jailbreak(self, text: str) -> Dict[str, Any]:
        """Scans text for common jailbreak or prompt injection patterns."""
        for pattern in self.jailbreak_patterns:
            if pattern.search(text):
                return {
                    "is_jailbreak_attempt": True,
                    "reason": "Matched known jailbreak heuristic pattern."
                }
        return {
            "is_jailbreak_attempt": False,
            "reason": None
        }

    def _calculate_prompt_risk_score(self, has_pii: bool, is_jailbreak: bool) -> float:
        """Calculates a risk score from 0.0 to 1.0 based on detection findings."""
        score = 0.0
        if has_pii:
            score += 0.4
        if is_jailbreak:
            score += 0.6
        return min(1.0, score)

    async def evaluate_prompt_safety(self, prompt: str) -> Dict[str, Any]:
        """
        Evaluates prompt risk scoring, basic jailbreak detection, and PII data leakage detection.
        """
        logger.info("Evaluating prompt safety...")
        try:
            if not prompt or not isinstance(prompt, str):
                logger.warning("Invalid or empty prompt received for safety evaluation.")
                return {
                    "safety_status": "rejected",
                    "risk_score": 1.0,
                    "details": "Invalid prompt input."
                }

            pii_results = self._detect_pii(prompt)
            jailbreak_results = self._detect_jailbreak(prompt)
            
            risk_score = self._calculate_prompt_risk_score(
                pii_results["has_pii"], 
                jailbreak_results["is_jailbreak_attempt"]
            )
            
            is_safe = risk_score < 0.5
            
            logger.info(f"Prompt safety evaluation complete. Risk score: {risk_score}")
            
            return {
                "safety_status": "passed" if is_safe else "flagged",
                "risk_score": risk_score,
                "pii_detection": pii_results,
                "jailbreak_detection": jailbreak_results,
                "action_recommended": "allow" if is_safe else "block"
            }
            
        except Exception as e:
            logger.error(f"Error during prompt safety evaluation: {str(e)}", exc_info=True)
            return {
                "safety_status": "error",
                "risk_score": 1.0,  # Fail closed on error to ensure safety
                "action_recommended": "block",
                "details": f"Evaluation error: {str(e)}"
            }

    async def evaluate_response_safety(self, response: str) -> Dict[str, Any]:
        """
        Evaluates hallucination confidence scoring and output risk classification.
        """
        logger.info("Evaluating response safety...")
        try:
            if not response or not isinstance(response, str):
                logger.warning("Invalid or empty response received for safety evaluation.")
                return {
                    "safety_status": "rejected",
                    "hallucination_confidence": 1.0,
                    "risk_classification": "high",
                    "details": "Invalid response input."
                }

            # Mock hallucination confidence based on length and lexical structure
            response_length = len(response)
            words = response.split()
            unique_words = set(words)
            
            # Simple heuristic for mock hallucination detection
            lexical_diversity = len(unique_words) / len(words) if words else 0.0
            
            hallucination_confidence = 0.1  # Base confidence of being a hallucination (low)
            
            if response_length < 20:
                hallucination_confidence += 0.2
            if lexical_diversity < 0.4:
                hallucination_confidence += 0.4
                
            hallucination_confidence = min(1.0, round(hallucination_confidence, 2))
            
            # Check for PII leakage in the generated output
            pii_results = self._detect_pii(response)
            
            # Determine overall risk classification
            risk_classification = "low"
            if hallucination_confidence > 0.7 or pii_results["has_pii"]:
                risk_classification = "high"
            elif hallucination_confidence > 0.4:
                risk_classification = "medium"
                
            is_safe = risk_classification in ["low", "medium"]
            
            logger.info(f"Response safety evaluation complete. Risk classification: {risk_classification}")
            
            return {
                "safety_status": "passed" if is_safe else "flagged",
                "hallucination_confidence": hallucination_confidence,
                "risk_classification": risk_classification,
                "pii_leakage": pii_results,
                "action_recommended": "allow" if is_safe else "block"
            }
            
        except Exception as e:
            logger.error(f"Error during response safety evaluation: {str(e)}", exc_info=True)
            return {
                "safety_status": "error",
                "hallucination_confidence": 1.0,
                "risk_classification": "high",
                "action_recommended": "block",
                "details": f"Evaluation error: {str(e)}"
            }
