"""Interpreter for allow-listed conditions. No eval: only the operators in `ConditionOp` exist."""

from __future__ import annotations

from typing import Any

from app.form_engine.schema import Condition, FieldDefinition

_MAX_DEPTH = 6


def is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def evaluate(condition: Condition, values: dict[str, Any], _depth: int = 0) -> bool:
    if _depth > _MAX_DEPTH:
        raise ValueError("condition nesting is too deep")
    if condition.all is not None:
        return all(evaluate(c, values, _depth + 1) for c in condition.all)
    if condition.any is not None:
        return any(evaluate(c, values, _depth + 1) for c in condition.any)
    current = values.get(condition.field or "")
    match condition.op:
        case "eq":
            return bool(current == condition.value)
        case "neq":
            return bool(current != condition.value)
        case "in":
            return isinstance(condition.value, list) and current in condition.value
        case "not_empty":
            return not is_empty(current)
        case "empty":
            return is_empty(current)
    return False


def is_visible(field: FieldDefinition, values: dict[str, Any]) -> bool:
    return field.visible_when is None or evaluate(field.visible_when, values)


def is_required(field: FieldDefinition, values: dict[str, Any]) -> bool:
    if not is_visible(field, values):
        return False
    if field.type == "table":
        return (field.constraints.min_rows or 0) > 0 or field.required
    if field.required:
        return True
    return field.required_when is not None and evaluate(field.required_when, values)
