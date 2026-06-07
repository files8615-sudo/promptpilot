from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from typing import Dict, Any, Optional
import traceback
import json
import logging
from logging_config import api_logger

logger = logging.getLogger(__name__)

class PromptIntelligenceError(Exception):
    """Base exception for Prompt Intelligence System."""

    def __init__(self, message: str, status_code: int = 500, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.details = details or {}

class AuthenticationError(PromptIntelligenceError):
    """Authentication-related errors."""

    def __init__(self, message: str = "Authentication failed", details: Optional[Dict[str, Any]] = None):
        super().__init__(message, status_code=401, details=details)

class AuthorizationError(PromptIntelligenceError):
    """Authorization-related errors."""

    def __init__(self, message: str = "Insufficient permissions", details: Optional[Dict[str, Any]] = None):
        super().__init__(message, status_code=403, details=details)

class ValidationError(PromptIntelligenceError):
    """Input validation errors."""

    def __init__(self, message: str = "Invalid input data", details: Optional[Dict[str, Any]] = None):
        super().__init__(message, status_code=400, details=details)

class DatabaseError(PromptIntelligenceError):
    """Database operation errors."""

    def __init__(self, message: str = "Database operation failed", details: Optional[Dict[str, Any]] = None):
        super().__init__(message, status_code=500, details=details)

class LLMServiceError(PromptIntelligenceError):
    """LLM service errors."""

    def __init__(self, message: str = "LLM service error", details: Optional[Dict[str, Any]] = None):
        super().__init__(message, status_code=503, details=details)

class WebSocketError(PromptIntelligenceError):
    """WebSocket connection errors."""

    def __init__(self, message: str = "WebSocket error", details: Optional[Dict[str, Any]] = None):
        super().__init__(message, status_code=500, details=details)

def create_error_response(
    status_code: int,
    message: str,
    error_code: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None
) -> JSONResponse:
    """Create a standardized error response."""
    error_response = {
        "error": {
            "message": message,
            "code": error_code or f"HTTP_{status_code}",
            "details": details or {}
        }
    }

    return JSONResponse(
        status_code=status_code,
        content=error_response
    )

async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Global exception handler for FastAPI application."""

    # Log the exception internally without exposing implementation details to clients.
    api_logger.error(
        f"Unhandled exception in {request.method} {request.url.path}",
        error=exc,
        traceback=traceback.format_exc(),
        client_ip=getattr(request.client, 'host', 'unknown') if request.client else 'unknown'
    )

    # Handle known custom exceptions
    if isinstance(exc, PromptIntelligenceError):
        return create_error_response(
            status_code=exc.status_code,
            message=exc.message,
            error_code=type(exc).__name__,
            details=exc.details
        )

    # Handle FastAPI HTTPException
    if isinstance(exc, HTTPException):
        return create_error_response(
            status_code=exc.status_code,
            message=exc.detail,
            error_code="HTTP_EXCEPTION"
        )

    # P-04 companion: FatalIntegrityError must NEVER leak billing internals to clients.
    # Import lazily to avoid circular imports.
    try:
        from governance_service import FatalIntegrityError
        if isinstance(exc, FatalIntegrityError):
            api_logger.critical(
                "FatalIntegrityError in %s %s",
                request.method, request.url.path,
                exc_info=True,
            )
            return create_error_response(
                status_code=503,
                message="A critical billing error occurred. Our team has been alerted.",
                error_code="BILLING_ERROR",
            )
    except ImportError:
        pass

    # Handle Pydantic validation errors
    if isinstance(exc, RequestValidationError):
        return create_error_response(
            status_code=422,
            message="Validation error",
            error_code="VALIDATION_ERROR",
            details={"errors": exc.errors()}  # Simplified error details
        )

    # Handle other exceptions
    return create_error_response(
        status_code=500,
        message="Internal server error",
        error_code="INTERNAL_ERROR",
        details={}
    )

def handle_database_error(operation: str, error: Exception) -> DatabaseError:
    """Handle database-related errors."""
    # P-05: Strip raw error string from response — log it server-side only.
    # Raw SQLAlchemy errors expose table/column/constraint names and query fragments.
    # These details are invaluable for debugging but must never reach API clients.
    logger.error(
        "Database error during '%s': %s", operation, error, exc_info=True
    )
    return DatabaseError(
        message="Database operation failed",
        details={
            "operation": operation,
            "error_type": type(error).__name__,
            # "error_message" intentionally omitted — see server logs for details
        }
    )

def handle_auth_error(operation: str, error: Exception) -> AuthenticationError:
    """Handle authentication-related errors."""
    from logging_config import auth_logger

    auth_logger.error(
        f"Authentication error during {operation}",
        error=error,
        operation=operation
    )

    return AuthenticationError(
        message=f"Authentication failed: {operation}",
        details={
            "operation": operation,
            "error_type": type(error).__name__
        }
    )

def handle_llm_error(provider: str, operation: str, error: Exception) -> LLMServiceError:
    """Handle LLM service errors."""
    # P-05: Strip raw error string from response — log it server-side only.
    # LLM errors can expose provider API keys, internal model names, or endpoint URLs.
    logger.error(
        "LLM service error in provider='%s' operation='%s': %s",
        provider, operation, error, exc_info=True,
    )
    return LLMServiceError(
        message=f"LLM service error: {provider}",
        details={
            "provider": provider,
            "operation": operation,
            "error_type": type(error).__name__,
            # "error_message" intentionally omitted — see server logs for details
        }
    )

def validate_prompt_request(data: Dict[str, Any]) -> None:
    """Validate prompt analysis request data."""
    required_fields = ['raw_prompt']
    missing_fields = [field for field in required_fields if field not in data or not data[field]]

    if missing_fields:
        raise ValidationError(
            message="Missing required fields",
            details={"missing_fields": missing_fields}
        )

    if 'raw_prompt' in data and len(data['raw_prompt'].strip()) < 3:
        raise ValidationError(
            message="Prompt too short",
            details={"min_length": 3, "provided_length": len(data['raw_prompt'])}
        )

def validate_auth_request(data: Dict[str, Any]) -> None:
    """Validate authentication request data."""
    required_fields = ['username', 'password']
    missing_fields = [field for field in required_fields if field not in data or not data[field]]

    if missing_fields:
        raise ValidationError(
            message="Missing required authentication fields",
            details={"missing_fields": missing_fields}
        )

    if len(data['username']) < 3:
        raise ValidationError(
            message="Username too short",
            details={"min_length": 3}
        )

    if len(data['password']) < 6:
        raise ValidationError(
            message="Password too short",
            details={"min_length": 6}
        )

def validate_feedback_request(data: Dict[str, Any]) -> None:
    """Validate feedback submission request."""
    required_fields = ['analysis_id', 'rating']
    missing_fields = [field for field in required_fields if field not in data]

    if missing_fields:
        raise ValidationError(
            message="Missing required feedback fields",
            details={"missing_fields": missing_fields}
        )

    if not isinstance(data['rating'], int) or not (1 <= data['rating'] <= 5):
        raise ValidationError(
            message="Invalid rating value",
            details={"valid_range": "1-5", "provided": data['rating']}
        )