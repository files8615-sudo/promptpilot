import logging
import logging.handlers
import os
import json
import structlog
from datetime import datetime
from typing import Dict, Any

import re

def pii_scrubber(logger, log_method, event_dict):
    """Scrub PII from log events."""
    email_regex = re.compile(r'[\w\.-]+@[\w\.-]+\.\w+')
    
    # Scrub specific fields
    if "raw_prompt" in event_dict and isinstance(event_dict["raw_prompt"], str):
        event_dict["raw_prompt"] = "[REDACTED_PII]"
        
    # Recursively scrub strings for emails
    for k, v in event_dict.items():
        if isinstance(v, str):
            event_dict[k] = email_regex.sub('[EMAIL_REDACTED]', v)
            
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

def log_api_request(method: str, path: str, status_code: int, duration: float, user_id: int = None):
    """Log API request details."""
    api_logger.info(
        f"API Request: {method} {path}",
        status_code=status_code,
        duration=f"{duration:.3f}s",
        user_id=user_id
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