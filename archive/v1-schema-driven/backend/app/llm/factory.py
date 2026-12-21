"""Chooses the LLM provider from LLM_PROVIDER. Switching providers is a .env change, not a code change."""

from __future__ import annotations

from app.core.config import Settings
from app.llm.base import LLMProvider


def create_provider(settings: Settings) -> LLMProvider:
    match settings.llm_provider:
        case "ollama":
            from app.llm.ollama import OllamaProvider

            return OllamaProvider(settings)
        case "openai_compatible":
            from app.llm.openai_compatible import OpenAICompatibleProvider

            return OpenAICompatibleProvider(settings)
        case "bedrock":
            from app.llm.bedrock import BedrockProvider

            return BedrockProvider(settings)
        case "mock":
            if not settings.is_dev_like:
                raise RuntimeError("the mock LLM provider is only allowed when APP_ENV is local or test")
            from app.llm.mock import MockProvider

            return MockProvider(settings)
    raise RuntimeError(f"unknown LLM_PROVIDER {settings.llm_provider!r}")
