from app.ai_settings import AISettings
from app.services.ai.anthropic import AnthropicProvider
from app.services.ai.base import AIError, AIProvider, Completion
from app.services.ai.openai import OpenAIProvider

__all__ = ["AIError", "AIProvider", "Completion", "build_provider"]


def build_provider(settings: AISettings, key: str | None) -> AIProvider | None:
    """The provider chosen in ai.yaml, or None while its key is not set."""
    if not key:
        return None
    current = settings.current
    if settings.provider == "anthropic":
        return AnthropicProvider(current.model, key, current.effort)
    if settings.provider == "openai":
        return OpenAIProvider(current.model, key, current.base_url)
    raise ValueError(f"unknown AI provider: {settings.provider}")
