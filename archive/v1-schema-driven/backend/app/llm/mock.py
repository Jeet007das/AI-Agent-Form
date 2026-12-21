"""Deterministic mock LLM for tests and offline demos (APP_ENV local/test only).

It understands `label: value` pairs separated by `;` or new lines, for example
`project name: North Field Survey; type: survey; start: 2027-01-10; activities: Seismic scan 5 days`.
A bare reply answers the pending question. Test hooks in the message: `[mock:timeout]`,
`[mock:malformed]`, `[mock:malformed-once]`, `[mock:unavailable]`.
"""

from __future__ import annotations

import json
import re
from contextvars import ContextVar
from typing import Any

from app.core.config import Settings
from app.form_engine.schema import FormSchema
from app.llm.base import LLMCompletion, LLMProvider, LLMUnavailable, RetryableCallError
from app.llm.models import ExtractionRequest, ExtractionResult

_PAIR = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 _()]*?)\s*(?::|=)\s*(.+?)\s*$")
_ROW = re.compile(r"^\s*(.+?)\s*(?:,|for|-)?\s*(\d+)\s*(?:days?|d)\b(.*)$", re.IGNORECASE)
_ALIASES = {
    "name": "project_name",
    "project": "project_name",
    "type": "project_type",
    "start": "start_date",
    "end": "end_date",
    "region": "regions",
    "approval": "requires_approval",
    "justification": "approval_justification",
    "depth": "drilling_depth_m",
    "activity": "activities",
}


_current_request: ContextVar[ExtractionRequest | None] = ContextVar("mock_request", default=None)


class MockProvider(LLMProvider):
    name = "mock"

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.model = "mock"
        self._malformed_once_seen = False

    async def extract(self, request: ExtractionRequest) -> ExtractionResult:
        token = _current_request.set(request)
        try:
            return await super().extract(request)
        finally:
            _current_request.reset(token)

    async def _complete_json(self, messages: list[dict[str, str]]) -> LLMCompletion:
        request = _current_request.get()
        assert request is not None
        text = request.user_message
        if "[mock:unavailable]" in text:
            raise LLMUnavailable("mock provider unavailable")
        if "[mock:timeout]" in text:
            raise RetryableCallError("mock timeout")
        if "[mock:malformed]" in text:
            return LLMCompletion("this is not json")
        if "[mock:malformed-once]" in text and not self._malformed_once_seen:
            self._malformed_once_seen = True
            return LLMCompletion('{"intent": "fill_form", "candidates": "oops"}')
        return LLMCompletion(json.dumps(_extract(request)))


def _field_id(schema: FormSchema, key: str) -> str:
    k = key.strip().lower()
    for f in schema.fields:
        if k in (f.field_id, f.label.lower()):
            return f.field_id
    k = k.replace(" ", "_")
    return _ALIASES.get(k, _ALIASES.get(k.split("_")[0], k))


def _rows(text: str, field_id: str) -> list[dict[str, Any]]:
    ops = []
    for part in re.split(r"[,;]|\band\b", text):
        if not part.strip():
            continue
        m = _ROW.match(part)
        cells = [{"column_id": "activity_name", "value": (m.group(1) if m else part).strip()}]
        if m:
            cells.append({"column_id": "duration_days", "value": m.group(2)})
        ops.append({"op": "add_row", "field_id": field_id, "row_ref": "", "cells": cells, "evidence": part.strip()})
    return ops


def _extract(request: ExtractionRequest) -> dict[str, Any]:
    schema, text = request.schema, re.sub(r"\[mock:[a-z-]+\]", "", request.user_message).strip()
    result: dict[str, Any] = {
        "intent": "fill_form",
        "candidates": [],
        "row_operations": [],
        "clear_fields": [],
        "unknown_information": [],
        "reply": "",
    }
    if re.search(r"\b(submit|send it)\b", text, re.IGNORECASE):
        result["intent"] = "submit_request"
        return result
    pairs = [_PAIR.match(clause) for clause in re.split(r"[;\n]", text)]
    if not any(pairs) and request.pending_question:
        q = request.pending_question
        field = schema.field(q.get("field_id", ""))
        if field and field.type == "table":
            result["row_operations"] = _rows(text, field.field_id)
        elif field:
            result["candidates"].append(_candidate(field.type, field.field_id, text))
        return result
    if not any(pairs):
        result["intent"] = "question" if text.endswith("?") else "other"
        result["reply"] = "Tell me about the project and I will fill in the form."
        return result
    for m in pairs:
        if not m:
            continue
        key, value = m.group(1), m.group(2)
        if key.strip().lower() in ("clear", "remove"):
            result["clear_fields"].append({"field_id": _field_id(schema, value), "evidence": m.group(0)})
            continue
        if key.strip().lower().startswith("delete activity"):
            result["row_operations"].append(
                {
                    "op": "delete_row",
                    "field_id": "activities",
                    "row_ref": value,
                    "cells": [],
                    "evidence": m.group(0),
                }
            )
            continue
        field_id = _field_id(schema, key)
        field = schema.field(field_id)
        if field and field.type == "table":
            result["row_operations"] += _rows(value, field_id)
        else:
            result["candidates"].append(_candidate(field.type if field else "text", field_id, value))
    if re.search(r"\b(change|actually|instead)\b", text, re.IGNORECASE):
        result["intent"] = "correction"
    return result


def _candidate(kind: str, field_id: str, value: str) -> dict[str, Any]:
    is_multi = kind == "multi_select"
    return {
        "field_id": field_id,
        "value": "" if is_multi else value.strip(),
        "values": [v.strip() for v in re.split(r",| and ", value) if v.strip()] if is_multi else [],
        "evidence": value.strip(),
        "needs_clarification": False,
        "clarification_question": "",
    }
