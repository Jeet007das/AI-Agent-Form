"""Deterministic acceptance of resolved candidates, and choosing the one next clarification question."""

from __future__ import annotations

import uuid
from typing import Any

from app.form_engine.conditions import is_visible
from app.form_engine.options import OptionRegistry
from app.form_engine.resolver import Issue, Resolution, option_dicts
from app.form_engine.schema import FieldDefinition, FormSchema
from app.form_engine.validators import ValidationReport, check_rules, validate_value

_ISSUE_PRIORITY = {"ambiguous": 0, "needs_clarification": 1, "invalid": 2, "rule": 3, "missing": 4}


def _merge(values: dict[str, Any], accepted: dict[str, Any]) -> dict[str, Any]:
    merged = dict(values)
    for item in accepted["values"]:
        merged[item["field_id"]] = item["value"]
    for item in accepted["clears"]:
        merged[item["field_id"]] = None
    for op in accepted["row_ops"]:
        rows = [dict(r) for r in merged.get(op["field_id"]) or [] if isinstance(r, dict)]
        if op["op"] == "add_row":
            rows.append({"row_id": op["row_id"], **op["value"]})
        elif op["op"] == "update_row":
            rows = [{**r, **op["value"]} if r.get("row_id") == op["row_id"] else r for r in rows]
        else:
            rows = [r for r in rows if r.get("row_id") != op["row_id"]]
        merged[op["field_id"]] = rows
    return merged


def accept_candidates(
    schema: FormSchema, values: dict[str, Any], resolution: Resolution, options: OptionRegistry
) -> tuple[dict[str, Any], list[Issue]]:
    """Keeps only candidates that pass field validation and do not break a cross-field rule."""
    issues = list(resolution.issues)
    accepted: dict[str, Any] = {"values": [], "row_ops": [], "clears": list(resolution.clears)}

    for item in resolution.values:
        f = schema.field(item["field_id"])
        if f is None:
            continue
        errors = validate_value(f, item["value"], options)
        if errors:
            provider = options.for_field(f)
            opts = option_dicts(provider.search("", limit=10)) if provider and f.type != "autocomplete" else []
            issues.append(
                Issue(
                    "invalid",
                    f.field_id,
                    f"{f.label}: {errors[0]}",
                    f"{f.label}: {errors[0]} What should it be?",
                    opts,
                )
            )
            continue
        accepted["values"].append(item)

    for op in resolution.row_ops:
        table = schema.field(op["field_id"])
        if table is None:
            continue
        clean: dict[str, Any] = {}
        for column_id, cell in op["value"].items():
            column = table.column(column_id)
            errors = validate_value(column, cell, options) if column else ["unknown column"]
            if errors:
                label = column.label if column else column_id
                issues.append(
                    Issue(
                        "invalid",
                        table.field_id,
                        f"{label}: {errors[0]}",
                        f"{label}: {errors[0]} What should it be?",
                        column_id=column_id,
                        row_id=op["row_id"],
                    )
                )
            else:
                clean[column_id] = cell
        if op["op"] == "add_row" and any(c.required and c.column_id not in clean for c in table.columns):
            continue
        if op["op"] == "update_row" and not clean:
            continue
        accepted["row_ops"].append({**op, "value": clean})

    existing = {v["rule_id"] for v in check_rules(schema, values)}
    for violation in check_rules(schema, _merge(values, accepted)):
        if violation["rule_id"] in existing:
            continue
        touched = set(violation["fields"])
        accepted["values"] = [v for v in accepted["values"] if v["field_id"] not in touched]
        accepted["row_ops"] = [r for r in accepted["row_ops"] if r["field_id"] not in touched]
        labels = [schema.field(f).label.lower() for f in violation["fields"] if schema.field(f)]  # type: ignore[union-attr]
        issues.append(
            Issue(
                "rule",
                violation["fields"][0],
                violation["message"],
                f"{violation['message']} Could you check the {' and '.join(labels)}?",
            )
        )
    return accepted, issues


def question_for_missing(f: FieldDefinition, options: OptionRegistry) -> tuple[str, list[dict[str, str]]]:
    if f.type in ("select", "multi_select"):
        opts = option_dicts(f.options)
        question = f.ask or f"Which {f.label.lower()} is it: {', '.join(o['label'] for o in opts)}?"
        return question, opts
    if f.ask:
        return f.ask, []
    if f.type == "date":
        return f"What is the {f.label.lower()}?", []
    if f.type == "checkbox":
        return f"Should '{f.label}' be ticked?", [
            {"value": "true", "label": "Yes"},
            {"value": "false", "label": "No"},
        ]
    return f"What is the {f.label.lower()}?", []


def choose_clarification(
    schema: FormSchema,
    values: dict[str, Any],
    turn_issues: list[dict[str, Any]],
    report: ValidationReport,
    options: OptionRegistry,
) -> dict[str, Any] | None:
    """One focused question: this turn's problems first, then rule/field errors, then missing fields."""
    chosen: dict[str, Any] | None = None
    if turn_issues:
        chosen = sorted(turn_issues, key=lambda i: _ISSUE_PRIORITY.get(i["kind"], 9))[0]
    elif report.rule_violations:
        v = report.rule_violations[0]
        labels = [schema.field(f).label.lower() for f in v["fields"] if schema.field(f)]  # type: ignore[union-attr]
        chosen = {
            "kind": "rule",
            "field_id": v["fields"][0],
            "message": v["message"],
            "question": f"{v['message']} Could you check the {' and '.join(labels)}?",
            "options": [],
        }
    elif report.field_errors:
        field_id, errors = next(iter(report.field_errors.items()))
        f = schema.field(field_id)
        label = f.label if f else field_id
        chosen = {
            "kind": "invalid",
            "field_id": field_id,
            "message": errors[0],
            "question": f"{label}: {errors[0]} What should it be?",
            "options": [],
        }
    elif report.row_errors:
        field_id, rows = next(iter(report.row_errors.items()))
        row_id, columns = next(iter(rows.items()))
        column_id, errors = next(iter(columns.items()))
        table = schema.field(field_id)
        column = table.column(column_id) if table else None
        label = column.label if column else field_id
        chosen = {
            "kind": "invalid",
            "field_id": field_id,
            "column_id": column_id if column else None,
            "row_id": row_id,
            "message": errors[0],
            "question": f"One activity's {label.lower()} needs fixing: {errors[0]} What should it be?",
            "options": [],
        }
    elif report.missing_required:
        f = schema.field(report.missing_required[0])
        if f is not None and is_visible(f, values):
            question, opts = question_for_missing(f, options)
            chosen = {
                "kind": "missing",
                "field_id": f.field_id,
                "message": f"{f.label} is required.",
                "question": question,
                "options": opts,
            }
    if chosen is None:
        return None
    f = schema.field(chosen["field_id"])
    return {
        "clarification_id": str(uuid.uuid4()),
        "kind": chosen["kind"],
        "field_id": chosen["field_id"],
        "column_id": chosen.get("column_id"),
        "row_id": chosen.get("row_id"),
        "label": f.label if f else chosen["field_id"],
        "message": chosen.get("message", ""),
        "question": chosen["question"],
        "options": chosen.get("options") or [],
    }
