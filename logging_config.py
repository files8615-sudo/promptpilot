import logging
import logging.handlers
import os
import json
import re
import hashlib
import structlog
from datetime import datetime
from typing import Dict, Any


# ── PII Scrubbing Filter (GDPR Article 5 — Data Minimisation) ──────────────
# Intercepts every standard-library LogRecord and scrubs sensitive PII strings
# before they are written to any handler (console, file, Datadog, Loki, etc.).
_PII_PATTERNS = [
    # Email addresses
    (re.compile(r'[\w.\-+]+@[\w\-]+\.[\w.\-]+'), '[EMAIL_REDACTED]'),
    # US Social Security Numbers  (NNN-NN-NNNN or NNNNNNNNN)
    (re.compile(r'\b(?<!\d)(?:\d{3}-\d{2}-\d{4}|\d{9})(?!\d)\b'), '[SSN_REDACTED]'),
    # Credit / debit card numbers (13-19 digits, optional dashes/spaces)
    (re.compile(r'\b(?:\d[ -]?){13,19}\b'), '[CARD_REDACTED]'),
    # Bearer JWT tokens  (eyJ… base64url)
    (re.compile(r'Bearer\s+[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+'), 'Bearer [JWT_REDACTED]'),
    # Bare JWT tokens without Bearer prefix
    (re.compile(r'\beyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\b'), '[JWT_REDACTED]'),
    # Generic API keys / secrets (sk-, pk-, key=<32+hex/base64 chars>)
    (re.compile(r'(?:sk|pk|api[-_]?key|secret)[\-_]?[A-Za-z0-9]{20,}', re.IGNORECASE), '[APIKEY_REDACTED]'),
    # Phone numbers (E.164 / US formats)
    (re.compile(r'(?:\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4,}'), '[PHONE_REDACTED]'),
]


class PIIScrubbingFilter(logging.Filter):
    """
    Standard-library logging.Filter that scrubs known PII patterns from every
    LogRecord message and its formatted args before any handler writes it.

    Attach to the root logger so coverage is universal:
        logging.getLogger().addFilter(PIIScrubbingFilter())
    """
    def filter(self, record: logging.LogRecord) -> bool:  # always returns True
        try:
            from services.security.secret_scrubber import scrub_structured_data, scrub_string
            # Scrub the message string
            if isinstance(record.msg, str):
                record.msg = scrub_string(record.msg)
            # Scrub positional args that logging embeds via % formatting
            if record.args:
                record.args = scrub_structured_data(record.args)
        except Exception:  # never let the filter crash the logger
            pass
        return True

    @staticmethod
    def _scrub(text: str) -> str:
        from services.security.secret_scrubber import scrub_string
        return scrub_string(text)

def pii_scrubber(logger, log_method, event_dict):
    """Scrub PII and secrets from structured log events recursively."""
    from services.security.secret_scrubber import scrub_structured_data
    try:
        event_dict = scrub_structured_data(event_dict)
    except Exception:
        pass
    return event_dict


def setup_logging():
    """Set up structured logging using structlog for observable JSON logging."""
    project_dir = os.path.dirname(os.path.abspath(__file__))
    candidate_dirs = [
        os.getenv("LOG_DIR", "").strip(),
        os.path.join(project_dir, "logs"),
        "/tmp/agent_promte_logs",
    ]
    log_dir = None
    for candidate in candidate_dirs:
        if not candidate:
            continue
        try:
            os.makedirs(candidate, exist_ok=True)
            log_dir = candidate
            break
        except Exception:
            continue

    # Configure standard python logging to route to structlog
    structlog.configure(
        processors=[
            structlog.stdlib.add_log_level,
            structlog.stdlib.add_logger_name,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            pii_scrubber,
            structlog.processors.JSONRenderer()
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)

    # Attach the PII scrubbing filter to the root logger so it covers EVERY
    # handler that is attached now or in the future.
    pii_filter = PIIScrubbingFilter()
    root_logger.addFilter(pii_filter)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    root_logger.addHandler(console_handler)
    if log_dir:
        try:
            file_handler = logging.handlers.RotatingFileHandler(
                os.path.join(log_dir, 'app.log'),
                maxBytes=10*1024*1024,
                backupCount=5
            )
            file_handler.setLevel(logging.INFO)
            root_logger.addHandler(file_handler)
        except Exception:
            # Keep service healthy even if file logging cannot initialize.
            pass

    return root_logger

class StructuredLogger:
    """Structured logging utility for consistent log formatting."""

    def __init__(self, name: str):
        self.logger = logging.getLogger(name)

    def info(self, message: str, **kwargs):
        """Log info message with structured data."""
        self._log('info', message, **kwargs)

    def error(self, message: str, error: Exception = None, **kwargs):
        """Log error message with exception details."""
        if error:
            kwargs['error_type'] = type(error).__name__
            kwargs['error_message'] = str(error)

        self._log('error', message, **kwargs)

    def warning(self, message: str, **kwargs):
        """Log warning message."""
        self._log('warning', message, **kwargs)

    def debug(self, message: str, **kwargs):
        """Log debug message."""
        self._log('debug', message, **kwargs)

    def _log(self, level: str, message: str, **kwargs):
        """Internal logging method."""
        if kwargs:
            # Convert complex objects to strings for JSON serialization
            clean_kwargs = {}
            for key, value in kwargs.items():
                if isinstance(value, (dict, list)):
                    clean_kwargs[key] = json.dumps(value, default=str)
                else:
                    clean_kwargs[key] = str(value)

            message = f"{message} | {json.dumps(clean_kwargs)}"

        getattr(self.logger, level)(message)

# Global structured loggers
api_logger = StructuredLogger('api')
auth_logger = StructuredLogger('auth')
db_logger = StructuredLogger('database')
llm_logger = StructuredLogger('llm')
ws_logger = StructuredLogger('websocket')

# G-OBS-1: Pseudonymize user_id in log lines (GDPR Art.5 data minimisation).
# Set LOGGING_USER_ID_SALT to a random secret so the hash cannot be reversed.
# Ops can reproduce the hash for a known user_id to correlate across log lines.
_LOGGING_SALT = os.getenv("LOGGING_USER_ID_SALT", "")
if not _LOGGING_SALT:
    logging.getLogger(__name__).warning(
        "LOGGING_USER_ID_SALT is not set — user_id pseudonymization uses no salt. "
        "Set this env var in production to satisfy GDPR Art.5."
    )


def _pseudonymize_user_id(user_id) -> str:
    """Return a 12-char hex SHA-256 pseudonym for a user_id.

    G-OBS-1 FIX: Never log raw user_id — use this function instead.
    The pseudonym is consistent within a salt rotation period, allowing
    log correlation without exposing the real identifier.
    """
    if user_id is None:
        return "none"
    salted = f"{_LOGGING_SALT}:{user_id}"
    return hashlib.sha256(salted.encode()).hexdigest()[:12]


def log_api_request(method: str, path: str, status_code: int, duration: float, user_id: int = None):
    """Log API request details. user_id is pseudonymized (G-OBS-1)."""
    api_logger.info(
        f"API Request: {method} {path}",
        status_code=status_code,
        duration=f"{duration:.3f}s",
        user_id_hash=_pseudonymize_user_id(user_id),
    )

def log_auth_event(event: str, username: str, success: bool, **kwargs):
    """Log authentication events."""
    level = 'info' if success else 'warning'
    getattr(auth_logger, level)(
        f"Auth {event}: {username}",
        success=success,
        **kwargs
    )

def log_database_operation(operation: str, table: str, record_id: int = None, **kwargs):
    """Log database operations."""
    db_logger.info(
        f"DB {operation}: {table}",
        record_id=record_id,
        **kwargs
    )

def log_llm_request(provider: str, model: str, tokens: int = None, duration: float = None, **kwargs):
    """Log LLM API requests."""
    llm_logger.info(
        f"LLM Request: {provider}/{model}",
        tokens=tokens,
        duration=f"{duration:.3f}s" if duration else None,
        **kwargs
    )

def log_websocket_event(event: str, connection_count: int, **kwargs):
    """Log WebSocket events."""
    ws_logger.info(
        f"WebSocket {event}",
        connection_count=connection_count,
        **kwargs
    )