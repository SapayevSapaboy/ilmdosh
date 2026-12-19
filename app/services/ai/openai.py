"""OpenAI, or another service with the same Chat Completions address and JSON schemas."""

from typing import Any

import httpx

from app.services.ai.base import AIError, Completion

TIMEOUT_SECONDS = 150


class OpenAIProvider:
    name = "openai"

    def __init__(self, model: str, key: str, base_url: str, transport=None) -> None:
        self.model = model
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {key}"},
            timeout=TIMEOUT_SECONDS,
            transport=transport,
        )

    async def complete(self, system: str, data: str, schema: dict[str, Any]) -> Completion:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": data},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "answer", "strict": True, "schema": schema},
            },
        }
        try:
            response = await self._client.post("/chat/completions", json=body)
        except httpx.HTTPError:
            raise AIError("connection") from None
        if response.status_code != 200:
            raise AIError(f"status_{response.status_code}")
        try:
            answer = response.json()
            usage = answer.get("usage") or {}
            used = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
            choice = answer["choices"][0]
            text = choice["message"].get("content")
        except (ValueError, KeyError, IndexError, AttributeError):
            raise AIError("bad_answer") from None
        if choice.get("finish_reason") != "stop" or not text:
            raise AIError("stop", *used)
        return Completion(text, *used)

    async def close(self) -> None:
        await self._client.aclose()
