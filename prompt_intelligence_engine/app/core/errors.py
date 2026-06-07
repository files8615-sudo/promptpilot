from __future__ import annotations


class ApplicationError(Exception):
    """Base class for predictable application failures."""


class ConfigurationError(ApplicationError):
    """Raised when runtime configuration is incomplete or invalid."""


class ProviderError(ApplicationError):
    """Raised when an LLM provider call fails after retries."""


class CacheUnavailableError(ApplicationError):
    """Raised when Redis-backed cache operations cannot be performed."""


class NotFoundError(ApplicationError):
    """Raised when a requested database record does not exist."""