"""Local models through Ollama's native /api/chat, with grammar-constrained JSON (`format` = JSON schema)."""

from __future__ import annotations

import httpx

from app.core.config import Settings
from app.llm.base import LLMCompletion, LLMProvider, LLMUnavailable, RetryableCallError
from app.llm.models import EXTRACTION_JSON_SCHEMA


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        super().__init__(settings)
        self._client = client or httpx.AsyncClient(
            base_url=settings.effective_llm_base_url,
            timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=5),
        )
        self._capabilities: set[str] | None = None

    async def _model_capabilities(self) -> set[str]:
        if self._capabilities is None:
            try:
                response = await self._client.post("/api/show", json={"model": self.model}, timeout=10)
                self._capabilities = set(response.json().get("capabilities") or []) if response.is_success else set()
            except (httpx.HTTPError, ValueError):
                return set()
        return self._capabilities

    async def _complete_json(self, messages: list[dict[str, str]]) -> LLMCompletion:
        body: dict = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": EXTRACTION_JSON_SCHEMA,
            "options": {
                "temperature": self.settings.llm_temperature,
                "num_predict": self.settings.llm_max_output_tokens,
            },
            "keep_alive": "15m",
        }
        if "thinking" in await self._model_capabilities():
            body["think"] = False  # reasoning traces add latency and are not needed for extraction
        try:
            response = await self._client.post("/api/chat", json=body)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise RetryableCallError(type(exc).__name__) from exc
        if response.status_code == 404:
            raise LLMUnavailable(f"model '{self.model}' is not installed in Ollama (run: ollama pull {self.model})")
        if response.status_code == 429 or response.status_code >= 500:
            raise RetryableCallError(f"HTTP {response.status_code}")
        if response.status_code >= 400:
            raise LLMUnavailable(f"Ollama rejected the request (HTTP {response.status_code})")
        data = response.json()
        return LLMCompletion(
            text=(data.get("message") or {}).get("content") or "",
            input_tokens=data.get("prompt_eval_count"),
            output_tokens=data.get("eval_count"),
        )

    async def readiness(self) -> tuple[bool, str]:
        try:
            response = await self._client.get("/api/tags", timeout=3)
        except httpx.HTTPError as exc:
            return False, f"Ollama unreachable ({type(exc).__name__})"
        names = {m.get("name") for m in response.json().get("models", [])}
        if self.model not in names and f"{self.model}:latest" not in names:
            return False, f"model '{self.model}' is not pulled"
        return True, "reachable"

    async def aclose(self) -> None:
        await self._client.aclose()
