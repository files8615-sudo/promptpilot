"""
Secret Scrubber Service — Production Grade
Centralized structured secret scrubbing to recursively clean strings, nested JSON,
dictionaries, lists, exceptions, binary payloads, and telemetry attributes.
Includes semantic privacy governance to mask proprietary instructions and confidential data.
"""
from __future__ import annotations

import re
import json
import logging
from typing import Any
import math

logger = logging.getLogger(__name__)

def calculate_entropy(s: str) -> float:
    """Calculate Shannon entropy of a string."""
    if not s:
        return 0.0
    probabilities = [float(s.count(c)) / len(s) for c in set(s)]
    return -sum(p * math.log2(p) for p in probabilities)

def scrub_high_entropy_tokens(text: str, min_len: int = 24) -> str:
    """Scan string for high-entropy tokens (e.g. hex keys, base64 tokens) and redact them."""
    # Split by whitespace, commas, quotes, brackets, and structural delimiters
    tokens = re.split(r'([\s,;\'"\[\]{}()]+)', text)
    for i, token in enumerate(tokens):
        if not token or len(token) < min_len or any(c in token for c in ("://", "/", "\\", "@", ".")):
            continue
        # Only check tokens composed of typical base64/hex/alpha-numeric characters
        if re.match(r'^[a-zA-Z0-9_\-]+$', token):
            entropy = calculate_entropy(token)
            # Determine threshold dynamically based on alphabet (hex is max 4.0 entropy)
            is_hex = re.match(r'^[0-9a-fA-F]+$', token)
            threshold = 3.5 if is_hex else 4.2
            if entropy >= threshold:
                tokens[i] = "[HIGH_ENTROPY_SECRET_REDACTED]"
    return "".join(tokens)

# PII / Secret Regex Patterns
_PII_PATTERNS = [
    # Email addresses
    (re.compile(r'[\w.\-+]+@[\w\-]+\.[\w.\-]+'), '[EMAIL_REDACTED]'),
    # US Social Security Numbers (NNN-NN-NNNN or NNNNNNNNN)
    (re.compile(r'\b(?<!\d)(?:\d{3}-\d{2}-\d{4}|\d{9})(?!\d)\b'), '[SSN_REDACTED]'),
    # Credit / debit card numbers (13-19 digits, optional dashes/spaces)
    (re.compile(r'\b(?:\d[ -]?){13,19}\b'), '[CARD_REDACTED]'),
    # Bearer JWT tokens (eyJ… base64url)
    (re.compile(r'Bearer\s+[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+', re.IGNORECASE), 'Bearer [JWT_REDACTED]'),
    # Bare JWT tokens without Bearer prefix
    (re.compile(r'\beyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\b'), '[JWT_REDACTED]'),
    # Generic API keys / secrets (sk-, pk-, key=<32+hex/base64 chars>)
    (re.compile(r'(?:sk|pk|api[-_]?key|secret|password|passwd|token)[\-_]?[\w]{16,}', re.IGNORECASE), '[APIKEY_REDACTED]'),
    # Phone numbers (E.164 / US formats)
    (re.compile(r'(?:\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4,}'), '[PHONE_REDACTED]'),
]

# Sensitive keys to redact fully in dictionary structures
SENSITIVE_KEYS = {
    "password", "passwd", "secret", "token", "authorization", "api_key",
    "apikey", "raw_prompt", "credential", "ssn", "card", "private_key",
    "client_secret", "supabase_anon_key", "groq_api_key", "openai_api_key",
    "redis_url", "database_url"
}

# Keys that naturally contain high-entropy non-secret strings
EXCLUDED_ENTROPY_KEYS = {
    "payload", "hash", "id", "embedding", "vector", "signature", 
    "session_id", "trace_id", "span_id", "public_key", "certificate",
    "uuid", "compressed_id"
}

# Semantic / Contextual Secret Markers
SEMANTIC_SECRET_MARKERS = [
    (re.compile(r'\bCONFIDENTIAL\b', re.IGNORECASE), '[CONFIDENTIAL_REDACTED]'),
    (re.compile(r'\bINTERNAL[\s_]ONLY\b', re.IGNORECASE), '[INTERNAL_ONLY_REDACTED]'),
    (re.compile(r'\bCLASSIFIED\b', re.IGNORECASE), '[CLASSIFIED_REDACTED]'),
    (re.compile(r'\bPROPRIETARY\b', re.IGNORECASE), '[PROPRIETARY_REDACTED]'),
]

# System/Agent prompts to protect as intellectual property / semantic secrets
SYSTEM_PROMPT_PATTERNS = [
    (re.compile(r'You are Antigravity', re.IGNORECASE), '[SYSTEM_IDENTITY_REDACTED]'),
    (re.compile(r'You are an? (?:AI|coding|security) assistant', re.IGNORECASE), '[SYSTEM_ROLE_REDACTED]'),
    (re.compile(r'designed by the Google DeepMind team', re.IGNORECASE), '[SYSTEM_SOURCE_REDACTED]'),
]

# Prompt injection & proprietary business logic patterns
PROPRIETARY_INSTRUCTION_PATTERNS = [
    (re.compile(r'\b(?:ignore\s+previous\s+instructions|system\s+prompt|persona\s+configuration|CoT\s+guidelines|developer\s+guidelines)\b', re.IGNORECASE), '[INSTRUCTION_LEAK_PREVENTED]'),
    (re.compile(r'\b(?:internal\s+routing\s+strategy|margin\s+calculation\s+formula|proprietary\s+margin|routing\s+heuristic)\b', re.IGNORECASE), '[BUSINESS_LOGIC_REDACTED]'),
]

def scrub_string(text: str, skip_entropy: bool = False) -> str:
    """Apply regex and semantic pattern redactions to a plain text string."""
    if not text:
        return text
    
    # 1. Regex PII/Secret scrubbing
    for pattern, replacement in _PII_PATTERNS:
        text = pattern.sub(replacement, text)
        
    # 2. Semantic confidentiality scrubbing
    for pattern, replacement in SEMANTIC_SECRET_MARKERS:
        text = pattern.sub(replacement, text)
        
    # 3. System prompt IP protection scrubbing
    for pattern, replacement in SYSTEM_PROMPT_PATTERNS:
        text = pattern.sub(replacement, text)

    # 4. Prompt injection & business logic scrubbing
    for pattern, replacement in PROPRIETARY_INSTRUCTION_PATTERNS:
        text = pattern.sub(replacement, text)

    # 5. Dynamic high-entropy secret scrubbing (unless skipped by context)
    if not skip_entropy:
        text = scrub_high_entropy_tokens(text)
        
    return text

def scrub_structured_data(data: Any, context_key: str = "", strict_allowed_keys: set[str] | None = None) -> Any:
    """
    Recursively scrubs sensitive data, secrets, and PII from nested structures.
    Handles dict, list, tuple, set, Exception, bytes, and JSON strings.
    If strict_allowed_keys is provided, dictionaries will have any key not in this set dropped (deterministic allowlisting).
    """
    if data is None:
        return None

    # Handle string data (check for nested JSON first)
    if isinstance(data, str):
        stripped = data.strip()
        if (stripped.startswith("{") and stripped.endswith("}")) or (stripped.startswith("[") and stripped.endswith("]")):
            try:
                parsed = json.loads(stripped)
                scrubbed = scrub_structured_data(parsed, context_key=context_key, strict_allowed_keys=strict_allowed_keys)
                return json.dumps(scrubbed)
            except Exception:
                pass
        
        skip_entropy = any(excluded in context_key.lower() for excluded in EXCLUDED_ENTROPY_KEYS)
        return scrub_string(data, skip_entropy=skip_entropy)

    # Handle dictionary (recursively scrub keys/values)
    if isinstance(data, dict):
        scrubbed_dict = {}
        for k, v in data.items():
            # Deterministic allowlisting: if strict mode is on, drop unapproved keys entirely
            if strict_allowed_keys is not None and str(k) not in strict_allowed_keys:
                continue
                
            k_str = str(k).lower()
            # If the key itself is flagged as sensitive, redact its value
            if any(sensitive in k_str for sensitive in SENSITIVE_KEYS):
                scrubbed_dict[k] = "[REDACTED_SECRET]"
            else:
                scrubbed_dict[k] = scrub_structured_data(v, context_key=k_str, strict_allowed_keys=strict_allowed_keys)
        return scrubbed_dict

    # Handle list, tuple, set
    if isinstance(data, list):
        return [scrub_structured_data(item, context_key=context_key, strict_allowed_keys=strict_allowed_keys) for item in data]
    
    if isinstance(data, tuple):
        return tuple(scrub_structured_data(item, context_key=context_key, strict_allowed_keys=strict_allowed_keys) for item in data)
        
    if isinstance(data, set):
        return {scrub_structured_data(item, context_key=context_key, strict_allowed_keys=strict_allowed_keys) for item in data}

    # Handle bytes/bytearray (try decode as utf-8, else redact if it looks sensitive)
    if isinstance(data, (bytes, bytearray)):
        try:
            decoded = data.decode("utf-8")
            scrubbed_str = scrub_structured_data(decoded, context_key=context_key, strict_allowed_keys=strict_allowed_keys)
            return scrubbed_str.encode("utf-8")
        except Exception:
            # If it's a binary key format or contains secret markers in binary
            if any(marker.encode() in data for marker in [b"secret", b"private", b"token", b"key"]):
                return b"[BINARY_REDACTED_SECRET]"
            return data

    # Handle exceptions (redact exception messages and args)
    if isinstance(data, Exception):
        msg = scrub_string(str(data))
        args = tuple(scrub_structured_data(arg, context_key=context_key, strict_allowed_keys=strict_allowed_keys) for arg in data.args)
        return f"{type(data).__name__}({msg}) with args {args}"

    # Return other types as-is (int, float, bool, etc.)
    return data
