"""
errors/codes.py
===============
Single source of truth for all API error codes.

Replaces the current mix of raw HTTPException strings and ad-hoc error dicts.
Import ErrorCode and APIError instead of raising HTTPException directly.

Usage
-----
    from errors.codes import ErrorCode, APIError

    # In a route handler:
    raise APIError(ErrorCode.QUOTA_EXCEEDED, "You have used all 50 free analyses.")

    # Register the handler in api.py (already done via error_handling.py):
    @app.exception_handler(APIError)
    async def api_error_handler(request, exc):
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())
"""
from __future__ import annotations

from enum import Enum


class ErrorCode(str, Enum):
    # -- Authentication --------------------------------------------------------
    AUTH_TOKEN_INVALID            = "AUTH_001"
    AUTH_TOKEN_EXPIRED            = "AUTH_002"
    AUTH_INSUFFICIENT_PERMISSIONS = "AUTH_003"
    AUTH_TOKEN_MISSING            = "AUTH_004"
    AUTH_JWKS_UNAVAILABLE         = "AUTH_005"
    AUTH_ALGORITHM_FORBIDDEN      = "AUTH_006"
    AUTH_SESSION_REVOKED          = "AUTH_007"

    # -- Quota / Plan ----------------------------------------------------------
    QUOTA_EXCEEDED                = "QUOTA_001"
    PLAN_PROVIDER_NOT_ALLOWED     = "QUOTA_002"
    PLAN_FEATURE_NOT_AVAILABLE    = "QUOTA_004"
    BYOK_KEY_REQUIRED             = "QUOTA_005"

    # -- LLM / AI --------------------------------------------------------------
    LLM_PROVIDER_UNAVAILABLE      = "LLM_001"
    LLM_OUTPUT_SAFETY_FAILURE     = "LLM_002"
    LLM_TIMEOUT                   = "LLM_003"
    LLM_ALL_PROVIDERS_DOWN        = "LLM_004"
    LLM_CIRCUIT_OPEN              = "LLM_005"
    LLM_CONTEXT_TOO_LONG          = "LLM_006"

    # -- Billing ---------------------------------------------------------------
    BILLING_PAYMENT_FAILED        = "BILLING_001"
    BILLING_INTEGRITY_VIOLATION   = "BILLING_002"
    BILLING_SUBSCRIPTION_EXPIRED  = "BILLING_003"
    BILLING_WEBHOOK_REPLAY        = "BILLING_004"
    BILLING_INVALID_SIGNATURE     = "BILLING_005"

    # -- Input Validation ------------------------------------------------------
    INPUT_GUARDRAIL_TRIGGERED     = "INPUT_001"
    INPUT_VALIDATION_FAILED       = "INPUT_002"
    INPUT_TOO_LONG                = "INPUT_003"
    INPUT_EMPTY                   = "INPUT_004"
    INPUT_HONEYPOT_TRIGGERED      = "INPUT_005"

    # -- Rate Limiting ---------------------------------------------------------
    RATE_LIMIT_IP                 = "RL_001"
    RATE_LIMIT_AUTH               = "RL_002"
    RATE_LIMIT_WEBSOCKET          = "RL_003"
    RATE_LIMIT_TENANT             = "RL_004"

    # -- Database --------------------------------------------------------------
    DB_RECORD_NOT_FOUND           = "DB_001"
    DB_UNIQUE_CONSTRAINT          = "DB_002"
    DB_CONNECTION_FAILED          = "DB_003"

    # -- Governance ------------------------------------------------------------
    GOVERNANCE_POLICY_VIOLATION   = "GOV_001"
    GOVERNANCE_KILL_SWITCH_ACTIVE = "GOV_002"
    GOVERNANCE_BUDGET_EXCEEDED    = "GOV_003"

    # -- Webhook ---------------------------------------------------------------
    WEBHOOK_SIGNATURE_INVALID     = "WH_001"
    WEBHOOK_DUPLICATE             = "WH_002"
    WEBHOOK_PROCESSING_FAILED     = "WH_003"

    # -- System ----------------------------------------------------------------
    INTERNAL_ERROR                = "SYS_001"
    SERVICE_UNAVAILABLE           = "SYS_002"
    FEATURE_NOT_IMPLEMENTED       = "SYS_003"
    IDEMPOTENCY_CONFLICT          = "SYS_004"


# -- HTTP status mapping -------------------------------------------------------

_HTTP_STATUS_MAP: dict[ErrorCode, int] = {
    # Auth
    ErrorCode.AUTH_TOKEN_INVALID:            401,
    ErrorCode.AUTH_TOKEN_EXPIRED:            401,
    ErrorCode.AUTH_INSUFFICIENT_PERMISSIONS: 403,
    ErrorCode.AUTH_TOKEN_MISSING:            401,
    ErrorCode.AUTH_JWKS_UNAVAILABLE:         503,
    ErrorCode.AUTH_ALGORITHM_FORBIDDEN:      401,
    ErrorCode.AUTH_SESSION_REVOKED:          401,

    # Quota
    ErrorCode.QUOTA_EXCEEDED:                429,
    ErrorCode.PLAN_PROVIDER_NOT_ALLOWED:     403,
    ErrorCode.PLAN_FEATURE_NOT_AVAILABLE:    403,
    ErrorCode.BYOK_KEY_REQUIRED:             403,

    # LLM
    ErrorCode.LLM_PROVIDER_UNAVAILABLE:      503,
    ErrorCode.LLM_OUTPUT_SAFETY_FAILURE:     422,
    ErrorCode.LLM_TIMEOUT:                   504,
    ErrorCode.LLM_ALL_PROVIDERS_DOWN:        503,
    ErrorCode.LLM_CIRCUIT_OPEN:              503,
    ErrorCode.LLM_CONTEXT_TOO_LONG:          422,

    # Billing
    ErrorCode.BILLING_PAYMENT_FAILED:        402,
    ErrorCode.BILLING_INTEGRITY_VIOLATION:   500,
    ErrorCode.BILLING_SUBSCRIPTION_EXPIRED:  402,
    ErrorCode.BILLING_WEBHOOK_REPLAY:        200,  # idempotent: 200 on replay
    ErrorCode.BILLING_INVALID_SIGNATURE:     400,

    # Input
    ErrorCode.INPUT_GUARDRAIL_TRIGGERED:     422,
    ErrorCode.INPUT_VALIDATION_FAILED:       422,
    ErrorCode.INPUT_TOO_LONG:                422,
    ErrorCode.INPUT_EMPTY:                   422,
    ErrorCode.INPUT_HONEYPOT_TRIGGERED:      422,

    # Rate limit
    ErrorCode.RATE_LIMIT_IP:                 429,
    ErrorCode.RATE_LIMIT_AUTH:               429,
    ErrorCode.RATE_LIMIT_WEBSOCKET:          429,
    ErrorCode.RATE_LIMIT_TENANT:             429,

    # DB
    ErrorCode.DB_RECORD_NOT_FOUND:           404,
    ErrorCode.DB_UNIQUE_CONSTRAINT:          409,
    ErrorCode.DB_CONNECTION_FAILED:          503,

    # Governance
    ErrorCode.GOVERNANCE_POLICY_VIOLATION:   403,
    ErrorCode.GOVERNANCE_KILL_SWITCH_ACTIVE: 503,
    ErrorCode.GOVERNANCE_BUDGET_EXCEEDED:    429,

    # Webhook
    ErrorCode.WEBHOOK_SIGNATURE_INVALID:     400,
    ErrorCode.WEBHOOK_DUPLICATE:             200,
    ErrorCode.WEBHOOK_PROCESSING_FAILED:     500,

    # System
    ErrorCode.INTERNAL_ERROR:                500,
    ErrorCode.SERVICE_UNAVAILABLE:           503,
    ErrorCode.FEATURE_NOT_IMPLEMENTED:       501,
    ErrorCode.IDEMPOTENCY_CONFLICT:          409,
}


class APIError(Exception):
    """
    Structured API error with a machine-readable code, human message,
    and correct HTTP status code.

    Raise this instead of HTTPException in service and router code.
    Register the handler in api.py:

        @app.exception_handler(APIError)
        async def handle_api_error(request, exc):
            return JSONResponse(status_code=exc.http_status, content=exc.to_dict())
    """

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        http_status: int | None = None,
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.code        = code
        self.message     = message
        self.http_status = http_status if http_status is not None else _HTTP_STATUS_MAP.get(code, 500)
        self.details     = details or {}

    def to_dict(self) -> dict:
        payload: dict = {
            "error": self.code.value,
            "message": self.message,
        }
        if self.details:
            payload["details"] = self.details
        return payload

    def __repr__(self) -> str:
        return f"APIError(code={self.code!r}, status={self.http_status}, message={self.message!r})"


# -- Convenience factories -----------------------------------------------------

def quota_exceeded(quota_limit: int, quota_used: int, plan: str) -> APIError:
    return APIError(
        ErrorCode.QUOTA_EXCEEDED,
        f"Monthly quota of {quota_limit} analyses reached on the {plan} plan. Upgrade to continue.",
        details={"quota_limit": quota_limit, "quota_used": quota_used, "plan": plan},
    )


def provider_unavailable(provider: str, reason: str = "") -> APIError:
    return APIError(
        ErrorCode.LLM_PROVIDER_UNAVAILABLE,
        f"The {provider} provider is temporarily unavailable. Please try again shortly.",
        details={"provider": provider, "reason": reason},
    )


def not_found(resource: str, resource_id: int | str) -> APIError:
    return APIError(
        ErrorCode.DB_RECORD_NOT_FOUND,
        f"{resource} with id={resource_id!r} was not found.",
        details={"resource": resource, "id": str(resource_id)},
    )

