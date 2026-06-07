import os
import logging
import time
import re
from provider_minimax import generate as minimax_generate
from provider_glm import generate as glm_generate

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("ModelGateway")

# TEST_MODE: when true, gateway returns a deterministic, fast mock response
# Default to false so starting the server without TEST_MODE uses real providers
TEST_MODE_RAW = os.getenv("TEST_MODE", "false")
TEST_MODE = str(TEST_MODE_RAW).strip().lower() in ("1", "true", "yes")

logger.info(
    "[ModelGateway] Resolved mode: TEST_MODE=%s raw=%r minimax_key_present=%s glm_key_present=%s",
    TEST_MODE,
    TEST_MODE_RAW,
    bool(os.getenv("MINIMAX_API_KEY")),
    bool(os.getenv("GLM_API_KEY")),
)

# Fail fast if not in TEST_MODE and keys missing
if not TEST_MODE:
    MINIMAX_KEY = os.getenv("MINIMAX_API_KEY")
    GLM_KEY = os.getenv("GLM_API_KEY")
    if not MINIMAX_KEY or not GLM_KEY:
        raise RuntimeError("MINIMAX_API_KEY and GLM_API_KEY environment variables are required")
else:
    logger.info("[ModelGateway] Running in TEST_MODE — providers will not be called")


def scrub_pii(text: str) -> str:
    """Local named-entity recognition (NER) / PII scrubbing for Aegis OS zero-trust egress proxy."""
    if not text:
        return text
    patterns = {
        "EMAIL": r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}",
        "PHONE": r"(\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}",
        "CREDIT_CARD": r"\b(?:\d[ -]*?){13,16}\b",
        "SSN": r"\b\d{3}-\d{2}-\d{4}\b",
        "IPV4": r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
        "DATABASE_CONNECTION": r"(postgresql|mysql|mongodb|sqlite|redis):\/\/[a-zA-Z0-9_:@.\-/]+",
        "PRIVATE_KEY": r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----",
        "CONFIDENTIAL_MARKING": r"(?i)\b(company confidential|internal use only|under nda)\b",
        "SYSTEM_PATH": r"\b([a-zA-Z]:\\[a-zA-Z0-9_\-\\]+|\/[a-zA-Z0-9_\-]+(?:\/[a-zA-Z0-9_\-]+)+)\b",
        "MEDICAL_TERM": r"\b(PATIENT-\d{4,8}|DRUG-[A-Z0-9]{4,10})\b",
        "STRUCTURAL_CONFIG": r"(\{[\s\"]*[a-zA-Z0-9_-]+[\s\"]*:\s*[\s\S]*?\})",
        "CREDENTIAL": r"(?i)(api[-_]?key|bearer|token|secret|password|passwd|private[-_]?key)[\s:=']+(\b[a-zA-Z0-9-_]{16,}\b|\"[^\"]+\"|'[^']+')"
    }
    modified_text = text
    for key, pattern in patterns.items():
        if key == "CREDENTIAL":
            def replacer(match):
                prefix = match.group(1)
                return f"{prefix}: [CREDENTIAL]"
            modified_text = re.sub(pattern, replacer, modified_text)
        else:
            modified_text = re.sub(pattern, f"[{key}]", modified_text)
    return modified_text


def generate_response(prompt: str) -> dict:
    # 1. Zero-Trust Egress Filtering: Scrub PII Named Entities locally prior to egress routing
    scrubbed_prompt = scrub_pii(prompt)
    if scrubbed_prompt != prompt:
        logger.info("[ModelGateway] PII scrubbed from prompt prior to egress.")

    if TEST_MODE:
        start = time.monotonic()
        output = f"TEST-MODE ECHO: {scrubbed_prompt}"
        latency_ms = int((time.monotonic() - start) * 1000)
        logger.info("[ModelGateway] TEST_MODE: returning mock response")
        return {"success": True, "provider": "mock", "output": output, "latency_ms": latency_ms}

    logger.info("[ModelGateway] Primary attempt: minimax")
    primary = minimax_generate(scrubbed_prompt, timeout=5.0)
    if primary.get("success"):
        logger.info("[ModelGateway] Final provider used: minimax")
        return {"success": True, "provider": "minimax", "output": primary["output"], "latency_ms": primary.get("latency_ms", 0)}

    logger.info("[ModelGateway] Fallback triggered: glm")
    fallback = glm_generate(scrubbed_prompt, timeout=8.0)
    if fallback.get("success"):
        logger.info("[ModelGateway] Final provider used: glm")
        return {"success": True, "provider": "glm", "output": fallback["output"], "latency_ms": fallback.get("latency_ms", 0)}

    logger.error("[ModelGateway] All providers failed")
    return {"success": False, "provider": "none", "error": "All providers failed"}

