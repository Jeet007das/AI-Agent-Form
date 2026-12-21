"""Typed, allow-listed patch protocol shared with the React client.

A patch is built from validated candidates, checked again as a whole (atomic: any bad operation rejects
the patch), and applied identically on the server and in React. Overwrites and deletions are never
silent: they set `requires_confirmation`, and the user applies or rejects the patch explicitly.
"""

from __future__ import annotations

import copy
import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.form_engine.conditions import is_empty
from app.form_engine.options import OptionRegistry
from app.form_engine.schema import ID_PATTERN, ROW_ID_PATTERN, ColumnDefinition, FieldDefinition, FormSchema
from app.form_engine.validators import ROW_ID_RE, validate_value

PatchSource = Literal["conversation", "clarification", "manual", "undo"]


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field_id: str = Field(pattern=ID_PATTERN)
    source: PatchSource = "conversation"


class SetFieldOp(_Op):
    op: Literal["set_field"] = "set_field"
    value: Any


class ClearFieldOp(_Op):
    op: Literal["clear_field"] = "clear_field"


class SetSelectionOp(_Op):
    op: Literal["set_selection"] = "set_selection"
    value: list[str]


class AddRowOp(_Op):
    op: Literal["add_row"] = "add_row"
    row_id: str = Field(pattern=ROW_ID_PATTERN)
    value: dict[str, Any]


class UpdateRowOp(_Op):
    op: Literal["update_row"] = "update_row"
    row_id: str = Field(pattern=ROW_ID_PATTERN)
    value: dict[str, Any]


class DeleteRowOp(_Op):
    op: Literal["delete_row"] = "delete_row"
    row_id: str = Field(pattern=ROW_ID_PATTERN)


PatchOperation = Annotated[
    SetFieldOp | ClearFieldOp | SetSelectionOp | AddRowOp | UpdateRowOp | DeleteRowOp,
    Field(discriminator="op"),
]


class PatchChange(BaseModel):
    """Human-readable summary line for one operation (before/after for review and undo)."""

    op: str
    field_id: str
    label: str
    row_id: str | None = None
    before: Any = None
    after: Any = None
    before_display: str = ""
    after_display: str = ""
    overwrite: bool = False
    destructive: bool = False


class FormPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    patch_id: str
    form_id: str
    schema_version: str
    base_revision: int = Field(ge=0)
    operations: list[PatchOperation] = Field(min_length=1, max_length=100)
    requires_confirmation: bool = False
    summary: list[PatchChange] = []


def display_value(definition: FieldDefinition | ColumnDefinition, value: Any, options: OptionRegistry) -> str:
    if is_empty(value):
        return "(empty)"
    if definition.type == "checkbox":
        return "Yes" if value else "No"
    if definition.type in ("select", "autocomplete", "multi_select"):
        provider = options.for_field(definition)
        items = value if isinstance(value, list) else [value]
        labels = []
        for item in items:
            option = provider.get(str(item)) if provider else None
            labels.append(option.label if option else str(item))
        return ", ".join(labels)
    if definition.type == "table" and isinstance(value, list):
        return f"{len(value)} row{'s' if len(value) != 1 else ''}"
    return str(value)


def row_display(table: FieldDefinition, row: dict[str, Any], options: OptionRegistry) -> str:
    parts = [
        display_value(c, row.get(c.column_id), options) for c in table.columns if not is_empty(row.get(c.column_id))
    ]
    return " · ".join(parts) or "(empty row)"


def _rows(values: dict[str, Any], field_id: str) -> list[dict[str, Any]]:
    rows = values.get(field_id)
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def build_patch(
    schema: FormSchema,
    values: dict[str, Any],
    base_revision: int,
    accepted: dict[str, Any],
    options: OptionRegistry,
    source: PatchSource = "conversation",
) -> FormPatch | None:
    """Turns accepted candidates into a patch. Returns None when nothing would change."""
    operations: list[Any] = []
    summary: list[PatchChange] = []

    for item in accepted.get("values", []):
        f = schema.field(item["field_id"])
        if f is None:
            continue
        before, after = values.get(f.field_id), item["value"]
        if before == after:
            continue
        overwrite = not is_empty(before) and not (f.type == "checkbox" and before is False)
        if f.type == "multi_select":
            operations.append(SetSelectionOp(field_id=f.field_id, value=list(after), source=source))
        else:
            operations.append(SetFieldOp(field_id=f.field_id, value=after, source=source))
        summary.append(
            PatchChange(
                op=operations[-1].op,
                field_id=f.field_id,
                label=f.label,
                before=before,
                after=after,
                before_display=display_value(f, before, options),
                after_display=display_value(f, after, options),
                overwrite=overwrite,
            )
        )

    for item in accepted.get("clears", []):
        f = schema.field(item["field_id"])
        if f is None or is_empty(values.get(f.field_id)):
            continue
        before = values.get(f.field_id)
        operations.append(ClearFieldOp(field_id=f.field_id, source=source))
        summary.append(
            PatchChange(
                op="clear_field",
                field_id=f.field_id,
                label=f.label,
                before=before,
                after=None,
                before_display=display_value(f, before, options),
                after_display="(empty)",
                destructive=True,
            )
        )

    for item in accepted.get("row_ops", []):
        table = schema.field(item["field_id"])
        if table is None:
            continue
        existing = next((r for r in _rows(values, table.field_id) if r.get("row_id") == item["row_id"]), None)
        if item["op"] == "add_row":
            row = {"row_id": item["row_id"], **item["value"]}
            operations.append(
                AddRowOp(field_id=table.field_id, row_id=item["row_id"], value=item["value"], source=source)
            )
            summary.append(
                PatchChange(
                    op="add_row",
                    field_id=table.field_id,
                    label=table.label,
                    row_id=item["row_id"],
                    after=row,
                    after_display=row_display(table, row, options),
                )
            )
        elif item["op"] == "update_row" and existing is not None:
            changed = {k: v for k, v in item["value"].items() if existing.get(k) != v}
            if not changed:
                continue
            merged = {**existing, **changed}
            overwrite = any(not is_empty(existing.get(k)) for k in changed)
            operations.append(UpdateRowOp(field_id=table.field_id, row_id=item["row_id"], value=changed, source=source))
            summary.append(
                PatchChange(
                    op="update_row",
                    field_id=table.field_id,
                    label=table.label,
                    row_id=item["row_id"],
                    before=existing,
                    after=merged,
                    before_display=row_display(table, existing, options),
                    after_display=row_display(table, merged, options),
                    overwrite=overwrite,
                )
            )
        elif item["op"] == "delete_row" and existing is not None:
            operations.append(DeleteRowOp(field_id=table.field_id, row_id=item["row_id"], source=source))
            summary.append(
                PatchChange(
                    op="delete_row",
                    field_id=table.field_id,
                    label=table.label,
                    row_id=item["row_id"],
                    before=existing,
                    after=None,
                    before_display=row_display(table, existing, options),
                    after_display="(removed)",
                    destructive=True,
                )
            )

    if not operations:
        return None
    return FormPatch(
        patch_id=str(uuid.uuid4()),
        form_id=schema.form_id,
        schema_version=schema.version,
        base_revision=base_revision,
        operations=operations,
        requires_confirmation=any(c.overwrite or c.destructive for c in summary),
        summary=summary,
    )


def validate_patch(
    schema: FormSchema,
    values: dict[str, Any],
    patch: FormPatch,
    options: OptionRegistry,
    max_table_rows: int = 200,
) -> list[str]:
    """Problems with the patch as a whole. Any problem means the whole patch is rejected."""
    problems: list[str] = []
    if patch.form_id != schema.form_id or patch.schema_version != schema.version:
        return ["Patch is for a different form or schema version."]
    row_counts = {f.field_id: len(_rows(values, f.field_id)) for f in schema.fields if f.type == "table"}
    added: set[str] = set()
    for index, op in enumerate(patch.operations):
        f = schema.field(op.field_id)
        where = f"operation {index} ({op.op} {op.field_id})"
        if f is None:
            problems.append(f"{where}: unknown field")
            continue
        table_op = op.op in ("add_row", "update_row", "delete_row")
        if table_op != (f.type == "table"):
            problems.append(f"{where}: operation does not fit a {f.type} field")
            continue
        if op.op == "set_selection" and f.type != "multi_select":
            problems.append(f"{where}: set_selection is only for multi-select fields")
            continue
        if op.op == "set_field" and f.type == "multi_select":
            problems.append(f"{where}: use set_selection for multi-select fields")
            continue
        if isinstance(op, SetFieldOp | SetSelectionOp):
            if is_empty(op.value):
                problems.append(f"{where}: use clear_field to empty a field")
            else:
                problems.extend(f"{where}: {e}" for e in validate_value(f, op.value, options))
        if isinstance(op, AddRowOp | UpdateRowOp | DeleteRowOp):
            existing_ids = {r.get("row_id") for r in _rows(values, f.field_id)}
            if not ROW_ID_RE.match(op.row_id):
                problems.append(f"{where}: invalid row id")
            elif isinstance(op, AddRowOp):
                if op.row_id in existing_ids or op.row_id in added:
                    problems.append(f"{where}: row id already exists")
                added.add(op.row_id)
                row_counts[f.field_id] += 1
            elif op.row_id not in existing_ids:
                problems.append(f"{where}: row does not exist")
            elif isinstance(op, DeleteRowOp):
                row_counts[f.field_id] -= 1
            if isinstance(op, AddRowOp | UpdateRowOp):
                for key, cell in op.value.items():
                    column = f.column(key)
                    if column is None:
                        problems.append(f"{where}: unknown column '{key}'")
                    elif not is_empty(cell):
                        problems.extend(f"{where}: {column.label}: {e}" for e in validate_value(column, cell, options))
            if isinstance(op, AddRowOp):
                for column in f.columns:
                    if column.required and is_empty(op.value.get(column.column_id)):
                        problems.append(f"{where}: {column.label} is required")
    for field_id, count in row_counts.items():
        f = schema.field(field_id)
        limit = min((f.constraints.max_rows if f else None) or max_table_rows, max_table_rows)
        if count > limit:
            problems.append(f"{field_id}: more than {limit} rows")
    return problems


def apply_patch(values: dict[str, Any], patch: FormPatch) -> dict[str, Any]:
    """Applies a validated patch to a copy of the values."""
    result = copy.deepcopy(values)
    for op in patch.operations:
        if isinstance(op, SetFieldOp | SetSelectionOp):
            result[op.field_id] = copy.deepcopy(op.value)
        elif isinstance(op, ClearFieldOp):
            result[op.field_id] = None
        else:
            rows = [r for r in result.get(op.field_id) or [] if isinstance(r, dict)]
            if isinstance(op, AddRowOp):
                rows.append({"row_id": op.row_id, **copy.deepcopy(op.value)})
            elif isinstance(op, UpdateRowOp):
                rows = [{**r, **copy.deepcopy(op.value)} if r.get("row_id") == op.row_id else r for r in rows]
            else:
                rows = [r for r in rows if r.get("row_id") != op.row_id]
            result[op.field_id] = rows
    return result
