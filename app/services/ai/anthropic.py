"""Claude through the official SDK."""

from typing import Any

import anthropic

from app.services.ai.base import AIError, Completion

MAX_TOKENS = 16_000
TIMEOUT_SECONDS = 150
# When a safety filter declines a harmless topic, the API tries its recommended other model.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str, key: str, effort: str | None, http_client=None) -> None:
        self.model = model
        self._effort = effort or "medium"
        self._client = anthropic.AsyncAnthropic(
            api_key=key, timeout=TIMEOUT_SECONDS, max_retries=1, http_client=http_client
        )

    async def complete(self, system: str, data: str, schema: dict[str, Any]) -> Completion:
        try:
            response = await self._client.beta.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": data}],
                output_config={
                    "effort": self._effort,
                    "format": {"type": "json_schema", "schema": schema},
                },
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.RateLimitError:
            raise AIError("rate_limit") from None
        except anthropic.APIStatusError as exc:
            raise AIError(f"status_{exc.status_code}") from None
        except anthropic.APIConnectionError:
            raise AIError("connection") from None
        usage = response.usage
        used = (
            usage.input_tokens
            + (usage.cache_creation_input_tokens or 0)
            + (usage.cache_read_input_tokens or 0),
            usage.output_tokens,
        )
        if response.stop_reason != "end_turn":
            raise AIError(f"stop_{response.stop_reason}", *used)
        text = "".join(block.text for block in response.content if block.type == "text")
        return Completion(text, *used)

    async def close(self) -> None:
        await self._client.close()
