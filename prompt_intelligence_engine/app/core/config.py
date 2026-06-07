from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, Field


class AppConfig(BaseModel):
    service_name: str = "prompt-intelligence-engine"
    environment: str = "development"
    log_level: str = "INFO"

    api_v1_prefix: str = "/v1"
    database_url: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/prompt_intelligence"
    )
    redis_url: str = Field(default="redis://localhost:6379/0")

    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4.1-mini"

    anthropic_api_key: str | None = None
    anthropic_base_url: str = "https://api.anthropic.com/v1"
    anthropic_model: str = "claude-3-5-sonnet-20241022"

    llm_timeout_seconds: float = 60.0
    llm_retry_attempts: int = 3
    llm_retry_backoff_seconds: float = 0.75
    evaluation_threshold: float = 0.82
    cache_ttl_seconds: int = 1800
    memory_ttl_days: int = 30
    max_context_items: int = 12
    max_execution_iterations: int = 2

    @classmethod
    def from_env(cls) -> "AppConfig":
        values: dict[str, Any] = {
            "service_name": os.getenv("SERVICE_NAME", cls.model_fields["service_name"].default),
            "environment": os.getenv("ENVIRONMENT", cls.model_fields["environment"].default),
            "log_level": os.getenv("LOG_LEVEL", cls.model_fields["log_level"].default),
            "api_v1_prefix": os.getenv("API_V1_PREFIX", cls.model_fields["api_v1_prefix"].default),
            "database_url": os.getenv("DATABASE_URL", cls.model_fields["database_url"].default),
            "redis_url": os.getenv("REDIS_URL", cls.model_fields["redis_url"].default),
            "openai_api_key": os.getenv("OPENAI_API_KEY"),
            "openai_base_url": os.getenv("OPENAI_BASE_URL", cls.model_fields["openai_base_url"].default),
            "openai_model": os.getenv("OPENAI_MODEL", cls.model_fields["openai_model"].default),
            "anthropic_api_key": os.getenv("ANTHROPIC_API_KEY"),
            "anthropic_base_url": os.getenv("ANTHROPIC_BASE_URL", cls.model_fields["anthropic_base_url"].default),
            "anthropic_model": os.getenv("ANTHROPIC_MODEL", cls.model_fields["anthropic_model"].default),
            "llm_timeout_seconds": float(os.getenv("LLM_TIMEOUT_SECONDS", cls.model_fields["llm_timeout_seconds"].default)),
            "llm_retry_attempts": int(os.getenv("LLM_RETRY_ATTEMPTS", cls.model_fields["llm_retry_attempts"].default)),
            "llm_retry_backoff_seconds": float(
                os.getenv("LLM_RETRY_BACKOFF_SECONDS", cls.model_fields["llm_retry_backoff_seconds"].default)
            ),
            "evaluation_threshold": float(
                os.getenv("EVALUATION_THRESHOLD", cls.model_fields["evaluation_threshold"].default)
            ),
            "cache_ttl_seconds": int(os.getenv("CACHE_TTL_SECONDS", cls.model_fields["cache_ttl_seconds"].default)),
            "memory_ttl_days": int(os.getenv("MEMORY_TTL_DAYS", cls.model_fields["memory_ttl_days"].default)),
            "max_context_items": int(os.getenv("MAX_CONTEXT_ITEMS", cls.model_fields["max_context_items"].default)),
            "max_execution_iterations": int(
                os.getenv("MAX_EXECUTION_ITERATIONS", cls.model_fields["max_execution_iterations"].default)
            ),
        }
        return cls(**values)


@lru_cache
def get_config() -> AppConfig:
    return AppConfig.from_env()