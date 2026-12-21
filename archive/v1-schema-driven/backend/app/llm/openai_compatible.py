"""Any OpenAI-compatible Chat Completions endpoint: OpenAI, Azure OpenAI (v1 API), Groq, OpenRouter, vLLM,
LM Studio, or Ollama's /v1 endpoint."""

from __future__ import annotations

import httpx

from app.core.config import Settings
from app.llm.base import LLMCompletion, LLMProvider, LLMUnavailable, RetryableCallError
from app.llm.models import EXTRACTION_JSON_SCHEMA


class OpenAICompatibleProvider(LLMProvider):
    name = "openai_compatible"

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        super().__init__(settings)
        self._client = client or httpx.AsyncClient(
            base_url=settings.effective_llm_base_url,
            timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=10),
        )

    def _headers(self) -> dict[str, str]:
        key = self.settings.llm_api_key.get_secret_value()
        return {"Authorization": f"Bearer {key}"} if key else {}

    async def _complete_json(self, messages: list[dict[str, str]]) -> LLMCompletion:
        body: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": self.settings.llm_temperature,
            "max_tokens": self.settings.llm_max_output_tokens,
        }
        if self.settings.llm_structured_output == "json_schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "form_extraction", "strict": True, "schema": EXTRACTION_JSON_SCHEMA},
            }
        else:
            body["response_format"] = {"type": "json_object"}
        try:
            response = await self._client.post("chat/completions", json=body, headers=self._headers())
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise RetryableCallError(type(exc).__name__) from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise RetryableCallError(f"HTTP {response.status_code}")
        if response.status_code >= 400:
            raise LLMUnavailable(f"the model provider rejected the request (HTTP {response.status_code})")
        data = response.json()
        message = (data.get("choices") or [{}])[0].get("message") or {}
        usage = data.get("usage") or {}
        return LLMCompletion(
            text=message.get("content") or "",
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
        )

    async def readiness(self) -> tuple[bool, str]:
        try:
            response = await self._client.get("models", headers=self._headers(), timeout=3)
        except httpx.HTTPError as exc:
            return False, f"unreachable ({type(exc).__name__})"
        if response.status_code in (401, 403):
            return False, "credentials rejected"
        return True, "reachable"

    async def aclose(self) -> None:
        await self._client.aclose()
