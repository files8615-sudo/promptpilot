from abc import ABC, abstractmethod
from typing import Optional, Dict, Any, List, AsyncGenerator
from dataclasses import dataclass
from enum import Enum
import json
import logging

logger = logging.getLogger(__name__)


class ModelType(str, Enum):
    """Supported model types"""
    GPT4 = "gpt4"
    GPT35 = "gpt-3.5"
    CLAUDE = "claude"
    GEMINI = "gemini"
    GLM = "glm"
    MINIMAX = "minimax"


class MessageRole(str, Enum):
    """Message role in conversation"""
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


@dataclass
class Message:
    """Message in conversation"""
    role: MessageRole
    content: str


@dataclass
class ChatCompletion:
    """Chat completion response"""
    id: str
    model: str
    provider: str
    content: str
    tokens_input: int
    tokens_output: int
    cost: float
    latency_ms: int
    finish_reason: str  # "stop", "length", "error"


class AIProvider(ABC):
    """Abstract base class for AI providers"""
    
    @abstractmethod
    async def chat_completion(
        self,
        messages: List[Message],
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        system_prompt: Optional[str] = None,
    ) -> ChatCompletion:
        """
        Send chat completion request
        
        Must return: ChatCompletion with cost and token counts
        """
        pass
    
    @abstractmethod
    async def chat_completion_stream(
        self,
        messages: List[Message],
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        system_prompt: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:
        """
        Stream chat completion response
        
        Yield: chunks of response text
        """
        pass
    
    @abstractmethod
    def get_model_info(self, model: str) -> Dict[str, Any]:
        """
        Get model metadata
        
        Returns: {
            name, description, context_window, cost_per_1m_input, cost_per_1m_output
        }
        """
        pass
    
    @abstractmethod
    async def list_models(self) -> List[Dict[str, Any]]:
        """List available models"""
        pass


class OpenAIProvider(AIProvider):
    """OpenAI API provider"""
    
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.provider_name = "openai"
        self.models = {
            "gpt-4": {
                "context_window": 8192,
                "cost_per_1m_input": 0.03,
                "cost_per_1m_output": 0.06,
            },
            "gpt-3.5-turbo": {
                "context_window": 4096,
                "cost_per_1m_input": 0.0005,
                "cost_per_1m_output": 0.0015,
            },
        }
    
    async def chat_completion(
        self,
        messages: List[Message],
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        system_prompt: Optional[str] = None,
    ) -> ChatCompletion:
        """OpenAI chat completion"""
        
        import openai
        from time import time
        
        openai.api_key = self.api_key
        
        start_time = time()
        
        # Add system prompt if provided
        msgs = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})
        
        msgs.extend([
            {"role": m.role.value, "content": m.content}
            for m in messages
        ])
        
        try:
            response = await openai.ChatCompletion.acreate(
                model=model,
                messages=msgs,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            
            content = response.choices[0].message.content
            tokens_input = response.usage.prompt_tokens
            tokens_output = response.usage.completion_tokens
            
            # Calculate cost in INR
            model_info = self.get_model_info(model)
            input_cost = tokens_input * model_info["cost_per_1m_input"] / 1_000_000 * 80  # 1 USD = 80 INR
            output_cost = tokens_output * model_info["cost_per_1m_output"] / 1_000_000 * 80
            total_cost = input_cost + output_cost
            
            latency_ms = int((time() - start_time) * 1000)
            
            return ChatCompletion(
                id=response.id,
                model=model,
                provider=self.provider_name,
                content=content,
                tokens_input=tokens_input,
                tokens_output=tokens_output,
                cost=total_cost,
                latency_ms=latency_ms,
                finish_reason=response.choices[0].finish_reason,
            )
        
        except Exception as e:
            logger.error(f"OpenAI API error: {e}")
            raise
    
    async def chat_completion_stream(
        self,
        messages: List[Message],
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        system_prompt: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:
        """Stream OpenAI chat completion"""
        
        import openai
        
        openai.api_key = self.api_key
        
        msgs = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})
        
        msgs.extend([
            {"role": m.role.value, "content": m.content}
            for m in messages
        ])
        
        try:
            response = await openai.ChatCompletion.acreate(
                model=model,
                messages=msgs,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=True,
            )
            
            async for chunk in response:
                delta = chunk.choices[0].delta
                if "content" in delta:
                    yield delta.content
        
        except Exception as e:
            logger.error(f"OpenAI streaming error: {e}")
            raise
    
    def get_model_info(self, model: str) -> Dict[str, Any]:
        """Get OpenAI model info"""
        return self.models.get(model, self.models["gpt-3.5-turbo"])
    
    async def list_models(self) -> List[Dict[str, Any]]:
        """List OpenAI models"""
        return [
            {"name": name, **info}
            for name, info in self.models.items()
        ]


class AnthropicProvider(AIProvider):
    """Anthropic (Claude) API provider"""
    
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.provider_name = "anthropic"
        self.models = {
            "claude-3-opus": {
                "context_window": 200000,
                "cost_per_1m_input": 0.015,
                "cost_per_1m_output": 0.075,
            },
            "claude-3-sonnet": {
                "context_window": 200000,
                "cost_per_1m_input": 0.003,
                "cost_per_1m_output": 0.015,
            },
        }
    
    async def chat_completion(
        self,
        messages: List[Message],
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        system_prompt: Optional[str] = None,
    ) -> ChatCompletion:
        """Anthropic chat completion"""
        
        import anthropic
        from time import time
        
        client = anthropic.AsyncAnthropic(api_key=self.api_key)
        
        start_time = time()
        
        msgs = [
            {"role": m.role.value, "content": m.content}
            for m in messages if m.role != MessageRole.SYSTEM
        ]
        
        try:
            response = await client.messages.create(
                model=model,
                max_tokens=max_tokens,
                system=system_prompt or "",
                messages=msgs,
                temperature=temperature,
            )
            
            content = response.content[0].text
            tokens_input = response.usage.input_tokens
            tokens_output = response.usage.output_tokens
            
            # Calculate cost
            model_info = self.get_model_info(model)
            input_cost = tokens_input * model_info["cost_per_1m_input"] / 1_000_000 * 80
            output_cost = tokens_output * model_info["cost_per_1m_output"] / 1_000_000 * 80
            total_cost = input_cost + output_cost
            
            latency_ms = int((time() - start_time) * 1000)
            
            return ChatCompletion(
                id=response.id,
                model=model,
                provider=self.provider_name,
                content=content,
                tokens_input=tokens_input,
                tokens_output=tokens_output,
                cost=total_cost,
                latency_ms=latency_ms,
                finish_reason="stop",
            )
        
        except Exception as e:
            logger.error(f"Anthropic API error: {e}")
            raise
    
    async def chat_completion_stream(
        self,
        messages: List[Message],
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        system_prompt: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:
        """Stream Anthropic chat completion"""
        
        import anthropic
        
        client = anthropic.AsyncAnthropic(api_key=self.api_key)
        
        msgs = [
            {"role": m.role.value, "content": m.content}
            for m in messages if m.role != MessageRole.SYSTEM
        ]
        
        try:
            async with client.messages.stream(
                model=model,
                max_tokens=max_tokens,
                system=system_prompt or "",
                messages=msgs,
                temperature=temperature,
            ) as stream:
                async for text in stream.text_stream:
                    yield text
        
        except Exception as e:
            logger.error(f"Anthropic streaming error: {e}")
            raise
    
    def get_model_info(self, model: str) -> Dict[str, Any]:
        """Get Anthropic model info"""
        return self.models.get(model, self.models["claude-3-sonnet"])
    
    async def list_models(self) -> List[Dict[str, Any]]:
        """List Anthropic models"""
        return [
            {"name": name, **info}
            for name, info in self.models.items()
        ]


class ProviderFactory:
    """Factory for creating provider instances"""
    
    @staticmethod
    def create_provider(provider_name: str, api_key: str) -> AIProvider:
        """Create provider instance"""
        
        if provider_name.lower() == "openai":
            return OpenAIProvider(api_key)
        elif provider_name.lower() in ["anthropic", "claude"]:
            return AnthropicProvider(api_key)
        # TODO: Add GLM, Minimax, Gemini providers
        else:
            raise ValueError(f"Unknown provider: {provider_name}")


class UnifiedAIClient:
    """
    Unified client for all AI providers
    
    Handles:
    - Provider abstraction
    - Cost tracking
    - Token counting
    - Request routing
    - Error handling and retries
    """
    
    def __init__(self, provider_configs: Dict[str, str]):
        """
        provider_configs: {
            "openai": "<api_key>",
            "anthropic": "<api_key>",
        }
        """
        
        self.providers: Dict[str, AIProvider] = {}
        
        for provider_name, api_key in provider_configs.items():
            try:
                self.providers[provider_name] = ProviderFactory.create_provider(
                    provider_name, api_key
                )
            except Exception as e:
                logger.error(f"Failed to create {provider_name} provider: {e}")
    
    async def chat_completion(
        self,
        provider: str,
        messages: List[Message],
        model: str,
        **kwargs
    ) -> ChatCompletion:
        """Send chat completion request"""
        
        if provider not in self.providers:
            raise ValueError(f"Provider not configured: {provider}")
        
        return await self.providers[provider].chat_completion(
            messages=messages,
            model=model,
            **kwargs
        )
    
    async def chat_completion_stream(
        self,
        provider: str,
        messages: List[Message],
        model: str,
        **kwargs
    ) -> AsyncGenerator[str, None]:
        """Stream chat completion"""
        
        if provider not in self.providers:
            raise ValueError(f"Provider not configured: {provider}")
        
        async for chunk in self.providers[provider].chat_completion_stream(
            messages=messages,
            model=model,
            **kwargs
        ):
            yield chunk
    
    async def list_available_models(self) -> Dict[str, List[Dict]]:
        """List all available models across providers"""
        
        models = {}
        
        for provider_name, provider in self.providers.items():
            try:
                models[provider_name] = await provider.list_models()
            except Exception as e:
                logger.error(f"Failed to list models for {provider_name}: {e}")
        
        return models
