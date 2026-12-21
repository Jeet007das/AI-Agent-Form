"""Structured output contract for the LLM. The model proposes candidates; it never decides validity."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.form_engine.schema import FormSchema

Intent = Literal["fill_form", "correction", "question", "submit_request", "other"]
RowOp = Literal["add_row", "update_row", "delete_row"]

_TEXT = 2000


class _Out(BaseModel):
    model_config = ConfigDict(extra="ignore")


class CandidateOut(_Out):
    field_id: str = Field(max_length=64)
    value: str = Field(default="", max_length=_TEXT)
    values: list[str] = Field(default_factory=list, max_length=50)
    evidence: str = Field(default="", max_length=_TEXT)
    needs_clarification: bool = False
    clarification_question: str = Field(default="", max_length=500)


class CellOut(_Out):
    column_id: str = Field(max_length=64)
    value: str = Field(default="", max_length=_TEXT)


class RowOperationOut(_Out):
    op: RowOp
    field_id: str = Field(max_length=64)
    row_ref: str = Field(default="", max_length=200)
    cells: list[CellOut] = Field(default_factory=list, max_length=30)
    evidence: str = Field(default="", max_length=_TEXT)


class ClearOut(_Out):
    field_id: str = Field(max_length=64)
    evidence: str = Field(default="", max_length=_TEXT)


class ExtractionResult(_Out):
    intent: Intent
    candidates: list[CandidateOut] = Field(default_factory=list, max_length=60)
    row_operations: list[RowOperationOut] = Field(default_factory=list, max_length=60)
    clear_fields: list[ClearOut] = Field(default_factory=list, max_length=30)
    unknown_information: list[str] = Field(default_factory=list, max_length=30)
    reply: str = Field(default="", max_length=1000)


def _obj(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_STR = {"type": "string"}

# Hand-written so every provider accepts it: strict OpenAI json_schema (all properties required,
# no additionalProperties), Ollama's grammar-constrained `format`, and Bedrock tool input schemas.
EXTRACTION_JSON_SCHEMA: dict[str, Any] = _obj(
    {
        "intent": {
            "type": "string",
            "enum": ["fill_form", "correction", "question", "submit_request", "other"],
        },
        "candidates": {
            "type": "array",
            "items": _obj(
                {
                    "field_id": _STR,
                    "value": _STR,
                    "values": {"type": "array", "items": _STR},
                    "evidence": _STR,
                    "needs_clarification": {"type": "boolean"},
                    "clarification_question": _STR,
                }
            ),
        },
        "row_operations": {
            "type": "array",
            "items": _obj(
                {
                    "op": {"type": "string", "enum": ["add_row", "update_row", "delete_row"]},
                    "field_id": _STR,
                    "row_ref": _STR,
                    "cells": {"type": "array", "items": _obj({"column_id": _STR, "value": _STR})},
                    "evidence": _STR,
                }
            ),
        },
        "clear_fields": {"type": "array", "items": _obj({"field_id": _STR, "evidence": _STR})},
        "unknown_information": {"type": "array", "items": _STR},
        "reply": _STR,
    }
)


@dataclass
class ExtractionRequest:
    schema: FormSchema
    values: dict[str, Any]
    user_message: str
    today: date
    pending_question: dict[str, Any] | None = None
    recent_messages: list[dict[str, str]] = field(default_factory=list)
