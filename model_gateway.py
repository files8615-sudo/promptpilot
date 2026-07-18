import os
import logging
import time
import re

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("ModelGateway")

# TEST_MODE: when true, gateway returns a deterministic, fast mock response
# Default to false so starting the server without TEST_MODE uses real providers
TEST_MODE_RAW = os.getenv("TEST_MODE", "false")
TEST_MODE = str(TEST_MODE_RAW).strip().lower() in ("1", "true", "yes")

logger.info(
    "[ModelGateway] Resolved mode: TEST_MODE=%s raw=%r",
    TEST_MODE,
    TEST_MODE_RAW,
)

if TEST_MODE:
    logger.info("[ModelGateway] Running in TEST_MODE — providers will not be called")


def scrub_pii(text: str) -> str:
    """Local named-entity recognition (NER) / PII scrubbing for Aegis OS zero-trust egress proxy."""
    if not text:
        return text
    patterns = {
        "EMAIL": r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}",
        "PHONE": r"(\+?\d{1,3}[-.\\s]?)?\(?\d{3}\)?[-.\\s]?\d{3}[-.\\s]?\d{4}",
        "CREDIT_CARD": r"\b(?:\d[ -]*?){13,16}\b",
        "SSN": r"\b\d{3}-\d{2}-\d{4}\b",
        "IPV4": r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
        "DATABASE_CONNECTION": r"(postgresql|mysql|mongodb|sqlite|redis):\/\/[a-zA-Z0-9_:@.\-/]+",
        "PRIVATE_KEY": r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----",
        "CONFIDENTIAL_MARKING": r"(?i)\b(company confidential|internal use only|under nda)\b",
        "SYSTEM_PATH": r"\b([a-zA-Z]:\\[a-zA-Z0-9_\-\\]+|\/[a-zA-Z0-9_\-]+(?:\/[a-zA-Z0-9_\-]+)+)\b",
        "MEDICAL_TERM": r"\b(PATIENT-\d{4,8}|DRUG-[A-Z0-9]{4,10})\b",
        "STRUCTURAL_CONFIG": r"(\{[\s\"]*[a-zA-Z0-9_-]+[\s\"]*:\s*[\s\S]*?\})",
        "CREDENTIAL": r"(?i)(api[-_]?key|bearer|token|secret|password|passwd|private[-_]?key)[\s:=+']+(\b[a-zA-Z0-9-_]{16,}\b|\"[^\"]+\"|'[^']+')"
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
    """
    Legacy test-route gateway. In production use services/model_gateway.py.
    This function is kept for test_route.py and test_route_fixed.py compatibility only.
    """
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

    logger.error(
        "[ModelGateway] generate_response() called outside TEST_MODE. "
        "This file is a legacy test shim — use services/model_gateway.py for production routing."
    )
    return {"success": False, "provider": "none", "error": "Legacy gateway called outside TEST_MODE"}
