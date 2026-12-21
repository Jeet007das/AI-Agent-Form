"""AWS Bedrock through the Converse API. Structured output is forced with a single required tool whose input
schema is the extraction schema. Credentials come from the standard AWS chain (env vars, profile, role)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from app.core.config import Settings
from app.llm.base import LLMCompletion, LLMProvider, LLMUnavailable, RetryableCallError
from app.llm.models import EXTRACTION_JSON_SCHEMA

_TOOL = "submit_extraction"
_RETRYABLE = {
    "ThrottlingException",
    "ServiceUnavailableException",
    "ModelTimeoutException",
    "InternalServerException",
    "ModelNotReadyException",
}


class BedrockProvider(LLMProvider):
    name = "bedrock"

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        super().__init__(settings)
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "bedrock-runtime",
                region_name=settings.aws_region,
                config=Config(
                    read_timeout=settings.llm_timeout_seconds,
                    connect_timeout=10,
                    retries={"total_max_attempts": 1, "mode": "standard"},
                ),
            )
        self._client = client

    async def _complete_json(self, messages: list[dict[str, str]]) -> LLMCompletion:
        from botocore.exceptions import BotoCoreError, ClientError, ConnectionError, ReadTimeoutError

        system = [{"text": m["content"]} for m in messages if m["role"] == "system"]
        conversation = [
            {"role": m["role"], "content": [{"text": m["content"]}]} for m in messages if m["role"] != "system"
        ]
        try:
            response = await asyncio.to_thread(
                self._client.converse,
                modelId=self.model,
                system=system,
                messages=conversation,
                inferenceConfig={
                    "temperature": self.settings.llm_temperature,
                    "maxTokens": self.settings.llm_max_output_tokens,
                },
                toolConfig={
                    "tools": [
                        {
                            "toolSpec": {
                                "name": _TOOL,
                                "description": "Return the extracted form values.",
                                "inputSchema": {"json": EXTRACTION_JSON_SCHEMA},
                            }
                        }
                    ],
                    "toolChoice": {"tool": {"name": _TOOL}},
                },
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in _RETRYABLE:
                raise RetryableCallError(code) from exc
            raise LLMUnavailable(f"Bedrock rejected the request ({code or 'ClientError'})") from exc
        except (ReadTimeoutError, ConnectionError) as exc:
            raise RetryableCallError(type(exc).__name__) from exc
        except BotoCoreError as exc:
            raise LLMUnavailable(f"Bedrock call failed ({type(exc).__name__})") from exc

        blocks = response.get("output", {}).get("message", {}).get("content", [])
        tool_input = next((b["toolUse"]["input"] for b in blocks if "toolUse" in b), None)
        text = json.dumps(tool_input) if tool_input is not None else "".join(b.get("text", "") for b in blocks)
        usage = response.get("usage", {})
        return LLMCompletion(text=text, input_tokens=usage.get("inputTokens"), output_tokens=usage.get("outputTokens"))
