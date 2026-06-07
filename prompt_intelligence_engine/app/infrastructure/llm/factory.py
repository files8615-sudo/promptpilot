from __future__ import annotations

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.core.errors import ConfigurationError
from prompt_intelligence_engine.app.domain.models import ProviderName
from prompt_intelligence_engine.app.infrastructure.llm.anthropic_provider import AnthropicProvider
from prompt_intelligence_engine.app.infrastructure.llm.openai_provider import OpenAIProvider


class ProviderFactory:
    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._openai = OpenAIProvider(config.openai_api_key, config.openai_base_url) if config.openai_api_key else None
        self._anthropic = (
            AnthropicProvider(config.anthropic_api_key, config.anthropic_base_url) if config.anthropic_api_key else None
        )
        self.judge_model_name = config.openai_model if self._openai is not None else config.anthropic_model

    def resolve_execution_provider(self, preference: ProviderName | None):
        if preference == ProviderName.OPENAI and self._openai is not None:
            return self._openai
        if preference == ProviderName.ANTHROPIC and self._anthropic is not None:
            return self._anthropic
        if self._openai is not None:
            return self._openai
        if self._anthropic is not None:
            return self._anthropic
        raise ConfigurationError("At least one LLM provider key must be configured.")

    def get_provider(self, provider_name: ProviderName):
        if provider_name == ProviderName.OPENAI:
            if self._openai is None:
                raise ConfigurationError("OpenAI is not configured.")
            return self._openai
        if provider_name == ProviderName.ANTHROPIC:
            if self._anthropic is None:
                raise ConfigurationError("Anthropic is not configured.")
            return self._anthropic
        return self.resolve_execution_provider(None)

    def get_judge_provider(self):
        if self._openai is not None:
            return self._openai
        if self._anthropic is not None:
            return self._anthropic
        raise ConfigurationError("No LLM provider configured for evaluation.")

    def resolve_execution_model(self, provider_name: ProviderName) -> str:
        if provider_name == ProviderName.OPENAI:
            return self._config.openai_model
        return self._config.anthropic_model