from __future__ import annotations

from app.core.config import Settings
from app.providers.base import LLMProvider, ProviderError
from app.providers.http_providers import GeminiProvider, OpenAICompatibleProvider
from app.providers.mock_provider import MockLLMProvider


def build_provider(settings: Settings) -> LLMProvider:
    choice = settings.llm_provider
    if choice == "mock":
        return MockLLMProvider()
    if choice == "gemini":
        if not settings.gemini_api_key.strip():
            raise ProviderError(
                "GEMINI_API_KEY is missing. Add it to .env or switch provider back to 'mock' in Settings.",
                "gemini",
            )
        return GeminiProvider(
            api_key=settings.gemini_api_key.strip(),
            model=settings.gemini_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_prompt_chars=settings.llm_max_prompt_chars,
        )
    if choice == "openai":
        if not settings.openai_api_key.strip():
            raise ProviderError(
                "OPENAI_API_KEY is missing. Add it to .env or switch provider back to 'mock' in Settings.",
                "openai",
            )
        return OpenAICompatibleProvider(
            name="openai",
            base_url="https://api.openai.com/v1",
            api_key=settings.openai_api_key.strip(),
            model=settings.openai_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_prompt_chars=settings.llm_max_prompt_chars,
        )
    if choice == "groq":
        if not settings.groq_api_key.strip():
            raise ProviderError(
                "GROQ_API_KEY is missing. Add it to .env or switch provider back to 'mock' in Settings.",
                "groq",
            )
        return OpenAICompatibleProvider(
            name="groq",
            base_url="https://api.groq.com/openai/v1",
            api_key=settings.groq_api_key.strip(),
            model=settings.groq_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_prompt_chars=settings.llm_max_prompt_chars,
        )
    return MockLLMProvider()
