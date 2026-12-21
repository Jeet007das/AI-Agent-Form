"""Provider-neutral LLM interface: structured extraction with bounded retries and one repair attempt."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

from pydantic import ValidationError

from app.core.config import Settings
from app.llm.models import ExtractionRequest, ExtractionResult
from app.llm.prompts import build_messages

log = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


class LLMError(Exception):
    code = "LLM_UNAVAILABLE"
    retryable = True


class LLMUnavailable(LLMError):
    code = "LLM_UNAVAILABLE"


class LLMMalformedOutput(LLMError):
    code = "LLM_MALFORMED_OUTPUT"


class RetryableCallError(Exception):
    """Raised by providers for timeouts, 429s and 5xx responses; the base class retries these."""


@dataclass
class LLMCompletion:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


def parse_extraction(text: str) -> ExtractionResult:
    cleaned = _FENCE_RE.sub("", text.strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in output")
    return ExtractionResult.model_validate(json.loads(cleaned[start : end + 1]))


class LLMProvider(ABC):
    name = "base"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model = settings.llm_model

    async def extract(self, request: ExtractionRequest) -> ExtractionResult:
        messages = build_messages(request)
        completion = await self._call_with_retry(messages)
        try:
            return parse_extraction(completion.text)
        except (ValueError, ValidationError) as first_error:
            log.warning(
                "llm output malformed, attempting one repair",
                extra={"fields": {"provider": self.name, "problem": type(first_error).__name__}},
            )
            repair = [
                *messages,
                {"role": "assistant", "content": completion.text[:4000]},
                {
                    "role": "user",
                    "content": "That reply was not valid JSON for the required schema "
                    f"({_short(first_error)}). Reply again with only the corrected JSON object.",
                },
            ]
            second = await self._call_with_retry(repair)
            try:
                return parse_extraction(second.text)
            except (ValueError, ValidationError) as exc:
                raise LLMMalformedOutput("the model returned malformed output twice") from exc

    async def _call_with_retry(self, messages: list[dict[str, str]]) -> LLMCompletion:
        attempts = self.settings.llm_max_retries + 1
        for attempt in range(attempts):
            started = time.perf_counter()
            try:
                completion = await self._complete_json(messages)
            except RetryableCallError as exc:
                elapsed = round((time.perf_counter() - started) * 1000)
                log.warning(
                    "llm call failed",
                    extra={
                        "fields": {
                            "provider": self.name,
                            "attempt": attempt + 1,
                            "latency_ms": elapsed,
                            "reason": str(exc)[:200],
                        }
                    },
                )
                if attempt + 1 >= attempts:
                    raise LLMUnavailable("the language model did not respond") from exc
                await asyncio.sleep(min(8.0, 0.5 * 2**attempt) * random.uniform(0.5, 1.0))  # noqa: S311
                continue
            log.info(
                "llm call ok",
                extra={
                    "fields": {
                        "provider": self.name,
                        "model": self.model,
                        "attempt": attempt + 1,
                        "latency_ms": round((time.perf_counter() - started) * 1000),
                        "input_tokens": completion.input_tokens,
                        "output_tokens": completion.output_tokens,
                    }
                },
            )
            return completion
        raise LLMUnavailable("the language model did not respond")

    @abstractmethod
    async def _complete_json(self, messages: list[dict[str, str]]) -> LLMCompletion:
        """One provider call that should return a JSON object as text."""

    async def readiness(self) -> tuple[bool, str]:
        return True, "configured"

    async def aclose(self) -> None:
        return None


def _short(error: Exception) -> str:
    if isinstance(error, ValidationError):
        first = error.errors()[0]
        return f"{'.'.join(str(p) for p in first.get('loc', []))}: {first.get('msg')}"
    return str(error)[:200]
