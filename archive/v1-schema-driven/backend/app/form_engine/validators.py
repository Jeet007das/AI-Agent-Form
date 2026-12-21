"""Deterministic validation. This, not the LLM, decides whether values are valid."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.form_engine.conditions import is_empty, is_required, is_visible
from app.form_engine.options import OptionRegistry
from app.form_engine.schema import ColumnDefinition, FieldDefinition, FormSchema, Rule

ROW_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass
class ValidationReport:
    field_errors: dict[str, list[str]] = field(default_factory=dict)
    row_errors: dict[str, dict[str, dict[str, list[str]]]] = field(default_factory=dict)
    missing_required: list[str] = field(default_factory=list)
    rule_violations: list[dict[str, Any]] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not (self.field_errors or self.row_errors or self.missing_required or self.rule_violations)

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "field_errors": self.field_errors,
            "row_errors": self.row_errors,
            "missing_required": self.missing_required,
            "rule_violations": self.rule_violations,
        }


def parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _decimals(number: float | int) -> int:
    exponent = Decimal(str(number)).normalize().as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def validate_value(definition: FieldDefinition | ColumnDefinition, value: Any, options: OptionRegistry) -> list[str]:
    """Errors for one non-empty value against its field or column definition."""
    c = definition.constraints
    errors: list[str] = []
    kind = definition.type
    if kind in ("text", "textarea"):
        if not isinstance(value, str):
            return ["Must be text."]
        if c.min_length is not None and len(value.strip()) < c.min_length:
            errors.append(f"Must be at least {c.min_length} characters.")
        if c.max_length is not None and len(value) > c.max_length:
            errors.append(f"Must be at most {c.max_length} characters.")
        if c.pattern and not re.fullmatch(c.pattern, value):
            errors.append("Has the wrong format.")
    elif kind == "number":
        if isinstance(value, bool) or not isinstance(value, int | float):
            return ["Must be a number."]
        if c.min is not None and value < c.min:
            errors.append(f"Must be at least {c.min:g}.")
        if c.max is not None and value > c.max:
            errors.append(f"Must be at most {c.max:g}.")
        if c.precision is not None and _decimals(value) > c.precision:
            errors.append("Must be a whole number." if c.precision == 0 else f"Use at most {c.precision} decimals.")
    elif kind == "date":
        if parse_iso_date(value) is None:
            errors.append("Must be a date in YYYY-MM-DD format.")
    elif kind == "checkbox":
        if not isinstance(value, bool):
            errors.append("Must be true or false.")
    elif kind in ("select", "autocomplete"):
        provider = options.for_field(definition)
        if not isinstance(value, str) or provider is None or provider.get(value) is None:
            errors.append("Is not one of the allowed options.")
    elif kind == "multi_select":
        provider = options.for_field(definition)
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            return ["Must be a list of options."]
        if len(set(value)) != len(value):
            errors.append("Contains duplicates.")
        if provider is None or any(provider.get(v) is None for v in value):
            errors.append("Contains an option that is not allowed.")
        if c.min_items is not None and len(value) < c.min_items:
            errors.append(f"Choose at least {c.min_items}.")
        if c.max_items is not None and len(value) > c.max_items:
            errors.append(f"Choose at most {c.max_items}.")
    return errors


def validate_row(table: FieldDefinition, row: Any, options: OptionRegistry) -> dict[str, list[str]]:
    """Errors keyed by column id ('_row' for problems with the row itself)."""
    if not isinstance(row, dict) or not isinstance(row.get("row_id"), str) or not ROW_ID_RE.match(row["row_id"]):
        return {"_row": ["Row is malformed."]}
    errors: dict[str, list[str]] = {}
    unknown = set(row) - {"row_id"} - {c.column_id for c in table.columns}
    if unknown:
        errors["_row"] = ["Row has unknown columns."]
    for column in table.columns:
        value = row.get(column.column_id)
        if is_empty(value):
            if column.required:
                errors[column.column_id] = ["Required."]
            continue
        column_errors = validate_value(column, value, options)
        if column_errors:
            errors[column.column_id] = column_errors
    return errors


def _check_rule(rule: Rule, values: dict[str, Any]) -> bool:
    """True when the rule holds (or cannot be evaluated yet because inputs are missing)."""
    if rule.kind == "date_compare":
        left, right = (
            parse_iso_date(values.get(rule.left or "")),
            parse_iso_date(values.get(rule.right or "")),
        )
        if left is None or right is None:
            return True
        return {
            "gt": left > right,
            "gte": left >= right,
            "lt": left < right,
            "lte": left <= right,
            "eq": left == right,
        }[rule.operator or "eq"]
    if rule.kind == "table_unique":
        rows = values.get(rule.table or "") or []
        seen: set[str] = set()
        for row in rows if isinstance(rows, list) else []:
            cell = row.get(rule.column or "") if isinstance(row, dict) else None
            if isinstance(cell, str) and cell.strip():
                key = cell.strip().lower()
                if key in seen:
                    return False
                seen.add(key)
    return True


def check_rules(schema: FormSchema, values: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"rule_id": r.rule_id, "message": r.message, "fields": r.fields()}
        for r in schema.rules
        if not _check_rule(r, values)
    ]


def validate_draft(
    schema: FormSchema, values: dict[str, Any], options: OptionRegistry, max_table_rows: int = 200
) -> ValidationReport:
    report = ValidationReport()
    for f in schema.fields:
        if not is_visible(f, values):
            continue
        value = values.get(f.field_id)
        if f.type == "table":
            rows = value if isinstance(value, list) else []
            if value is not None and not isinstance(value, list):
                report.field_errors[f.field_id] = ["Must be a list of rows."]
            limit = min(f.constraints.max_rows or max_table_rows, max_table_rows)
            if not rows and is_required(f, values):
                report.missing_required.append(f.field_id)
            elif f.constraints.min_rows and len(rows) < f.constraints.min_rows:
                report.field_errors[f.field_id] = [f"Add at least {f.constraints.min_rows} rows."]
            if len(rows) > limit:
                report.field_errors[f.field_id] = [f"Use at most {limit} rows."]
            row_ids = [r.get("row_id") for r in rows if isinstance(r, dict)]
            if len(row_ids) != len(set(row_ids)):
                report.field_errors.setdefault(f.field_id, []).append("Row ids must be unique.")
            for row in rows:
                row_problems = validate_row(f, row, options)
                if row_problems:
                    row_id = row.get("row_id", "?") if isinstance(row, dict) else "?"
                    report.row_errors.setdefault(f.field_id, {})[str(row_id)] = row_problems
            continue
        if is_empty(value):
            if is_required(f, values):
                report.missing_required.append(f.field_id)
            continue
        errors = validate_value(f, value, options)
        if errors:
            report.field_errors[f.field_id] = errors
    report.rule_violations = check_rules(schema, values)
    return report


def check_draft_shape(schema: FormSchema, values: Any, max_table_rows: int) -> list[str]:
    """Structural checks for client-supplied drafts: known field ids and JSON shapes only.

    Value-level problems (too short, wrong option) are reported by `validate_draft`, not rejected here,
    so a user can save a half-finished form.
    """
    if not isinstance(values, dict):
        return ["Values must be an object."]
    problems: list[str] = []
    for field_id, value in values.items():
        f = schema.field(field_id)
        if f is None:
            problems.append(f"Unknown field '{field_id}'.")
            continue
        if value is None:
            continue
        if f.type == "table":
            if not isinstance(value, list) or len(value) > max_table_rows:
                problems.append(f"'{field_id}' must be a list of at most {max_table_rows} rows.")
            elif not all(isinstance(r, dict) and ROW_ID_RE.match(str(r.get("row_id", ""))) for r in value):
                problems.append(f"Every row in '{field_id}' needs a row_id.")
        elif f.type == "multi_select":
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                problems.append(f"'{field_id}' must be a list of strings.")
        elif f.type == "checkbox":
            if not isinstance(value, bool):
                problems.append(f"'{field_id}' must be true or false.")
        elif f.type == "number":
            if isinstance(value, bool) or not isinstance(value, int | float | str):
                problems.append(f"'{field_id}' must be a number.")
        elif not isinstance(value, str):
            problems.append(f"'{field_id}' must be a string.")
    return problems


def submission_payload(schema: FormSchema, values: dict[str, Any]) -> dict[str, Any]:
    """Visible fields only; hidden conditional fields are dropped."""
    return {
        f.field_id: values.get(f.field_id)
        for f in schema.fields
        if is_visible(f, values) and not is_empty(values.get(f.field_id))
    }
