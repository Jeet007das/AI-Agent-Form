"""Turns LLM candidates (raw strings) into typed values using trusted options and deterministic parsers.

Anything unknown is rejected; anything uncertain becomes an Issue that leads to one clarification question.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any, Literal

from dateutil import parser as date_parser

from app.form_engine.options import OptionRegistry
from app.form_engine.schema import ColumnDefinition, FieldDefinition, FormSchema, Option
from app.form_engine.validators import parse_iso_date
from app.llm.models import CandidateOut, ExtractionResult, RowOperationOut

IssueKind = Literal["invalid", "ambiguous", "missing", "rule", "needs_clarification"]

_NUMERIC_DATE = re.compile(r"^\s*(\d{1,4})[/.\-](\d{1,2})[/.\-](\d{1,4})\s*$")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_TRUE = {"true", "yes", "y", "1", "on", "required", "needed", "checked"}
_FALSE = {"false", "no", "n", "0", "off", "not required", "not needed", "unchecked", "none"}


@dataclass
class Issue:
    kind: IssueKind
    field_id: str
    message: str
    question: str
    options: list[dict[str, str]] = field(default_factory=list)
    column_id: str | None = None
    row_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Resolution:
    values: list[dict[str, Any]] = field(default_factory=list)
    row_ops: list[dict[str, Any]] = field(default_factory=list)
    clears: list[dict[str, Any]] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    rejected: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "values": self.values,
            "row_ops": self.row_ops,
            "clears": self.clears,
            "issues": [i.to_dict() for i in self.issues],
            "rejected": self.rejected,
        }


def new_row_id() -> str:
    return f"r_{uuid.uuid4().hex[:12]}"


def human_date(d: date) -> str:
    return f"{d.day} {d.strftime('%B %Y')}"


def parse_dates(text: str, today: date) -> list[date]:
    """All plausible readings of a date string. More than one means it is ambiguous."""
    t = text.strip()
    iso = parse_iso_date(t)
    if iso:
        return [iso]
    m = _NUMERIC_DATE.match(t)
    if m:
        a, b, c = m.groups()
        readings: set[date] = set()
        if len(a) == 4:
            candidates = [(int(a), int(b), int(c))]
        else:
            year = int(c) + 2000 if len(c) == 2 else int(c)
            candidates = [(year, int(b), int(a)), (year, int(a), int(b))]
        for y, mo, d in candidates:
            try:
                readings.add(date(y, mo, d))
            except ValueError:
                pass
        return sorted(readings)
    try:
        parsed = date_parser.parse(t, default=datetime(today.year, today.month, today.day), dayfirst=True)
    except (ValueError, OverflowError):
        return []
    return [parsed.date()]


def parse_number(text: str) -> float | int | None:
    t = re.sub(r"(?<=\d)[,_](?=\d{3}\b)", "", text.strip())
    m = _NUMBER.search(t)
    if not m:
        return None
    number = float(m.group())
    return int(number) if number.is_integer() else number


def parse_bool(text: str) -> bool | None:
    t = text.strip().lower()
    if t in _TRUE:
        return True
    if t in _FALSE:
        return False
    return None


def option_dicts(options: list[Option]) -> list[dict[str, str]]:
    return [{"value": o.value, "label": o.label} for o in options]


class _Resolver:
    def __init__(self, schema: FormSchema, values: dict[str, Any], options: OptionRegistry, today: date):
        self.schema = schema
        self.values = values
        self.options = options
        self.today = today
        self.out = Resolution()

    # ---- scalar parsing shared by fields and table columns ----
    def _typed(
        self,
        definition: FieldDefinition | ColumnDefinition,
        raw: str,
        raw_list: list[str],
        *,
        field_id: str,
        column_id: str | None = None,
        row_id: str | None = None,
    ) -> tuple[bool, Any]:
        """Returns (ok, value). When not ok, an Issue has been recorded."""
        label = definition.label
        kind = definition.type

        def issue(kind_: IssueKind, message: str, question: str, opts: list[dict[str, str]] | None = None):
            self.out.issues.append(
                Issue(kind_, field_id, message, question, opts or [], column_id=column_id, row_id=row_id)
            )
            return False, None

        if kind in ("text", "textarea"):
            return True, raw.strip()
        if kind == "number":
            number = parse_number(raw)
            if number is None:
                return issue("invalid", f"'{raw}' is not a number.", f"What number should {label} be?")
            return True, number
        if kind == "checkbox":
            flag = parse_bool(raw)
            if flag is None:
                return issue(
                    "invalid",
                    f"'{raw}' is not yes or no.",
                    f"Should '{label}' be ticked?",
                    [{"value": "true", "label": "Yes"}, {"value": "false", "label": "No"}],
                )
            return True, flag
        if kind == "date":
            readings = parse_dates(raw, self.today)
            if not readings:
                return issue(
                    "invalid",
                    f"'{raw}' is not a date I can read.",
                    f"What is the {label.lower()}? A format like 2027-01-31 works best.",
                )
            if len(readings) > 1:
                opts = [{"value": d.isoformat(), "label": human_date(d)} for d in readings]
                return issue(
                    "ambiguous",
                    f"'{raw}' could mean more than one date.",
                    f"Which {label.lower()} did you mean: " + " or ".join(o["label"] for o in opts) + "?",
                    opts,
                )
            return True, readings[0].isoformat()
        provider = self.options.for_field(definition)
        if provider is None:
            return issue("invalid", f"{label} has no option source.", f"What should {label} be?")
        if kind in ("select", "autocomplete"):
            matches = provider.resolve_text(raw)
            if len(matches) == 1:
                return True, matches[0].value
            if len(matches) > 1:
                return issue(
                    "ambiguous",
                    f"'{raw}' matches more than one option.",
                    f"Which {label.lower()} did you mean?",
                    option_dicts(matches[:8]),
                )
            all_opts = provider.search("", limit=8)
            return issue(
                "invalid",
                f"'{raw}' is not an allowed {label.lower()}.",
                f"Which {label.lower()} should it be?",
                option_dicts(all_opts),
            )
        if kind == "multi_select":
            items = raw_list or [p for p in re.split(r"[,;]| and ", raw) if p.strip()]
            chosen: list[str] = []
            for item in items:
                matches = provider.resolve_text(item)
                if len(matches) != 1:
                    return issue(
                        "invalid" if not matches else "ambiguous",
                        f"'{item.strip()}' is not one of the {label.lower()} options.",
                        f"Which {label.lower()} should I select?",
                        option_dicts(matches or provider.search("", limit=10)),
                    )
                if matches[0].value not in chosen:
                    chosen.append(matches[0].value)
            return True, chosen
        return issue("invalid", f"{label} cannot be set this way.", f"What should {label} be?")

    # ---- fields ----
    def candidate(self, c: CandidateOut) -> None:
        f = self.schema.field(c.field_id)
        if f is None:
            self.out.rejected.append({"field_id": c.field_id, "reason": "unknown_field"})
            return
        if f.type == "table":
            self.out.rejected.append({"field_id": c.field_id, "reason": "tables_need_row_operations"})
            return
        if c.needs_clarification:
            if f.type == "date" and c.value:
                ok, _ = self._typed(f, c.value, [], field_id=f.field_id)
                if not ok:
                    return
            question = c.clarification_question.strip() or f"Could you confirm the {f.label.lower()}?"
            self.out.issues.append(Issue("needs_clarification", f.field_id, "The value was unclear.", question))
            return
        if not c.value.strip() and not c.values:
            return
        ok, value = self._typed(f, c.value, c.values, field_id=f.field_id)
        if ok and value not in ("", None):
            self.out.values = [v for v in self.out.values if v["field_id"] != f.field_id]
            self.out.values.append({"field_id": f.field_id, "value": value, "evidence": c.evidence[:300]})

    # ---- table rows ----
    def _find_row(self, table: FieldDefinition, ref: str) -> dict[str, Any] | None:
        rows = [r for r in self.values.get(table.field_id) or [] if isinstance(r, dict)]
        ref_norm = ref.strip().lower()
        if not ref_norm:
            return None
        for row in rows:
            if row.get("row_id") == ref.strip():
                return row
        name_columns = [c.column_id for c in table.columns if c.type == "text"]
        matches = [r for r in rows if any(str(r.get(col, "")).strip().lower() == ref_norm for col in name_columns)]
        return matches[0] if len(matches) == 1 else None

    def _cells(self, table: FieldDefinition, op: RowOperationOut, row_id: str) -> dict[str, Any]:
        cells: dict[str, Any] = {}
        for cell in op.cells:
            column = table.column(cell.column_id)
            if column is None:
                self.out.rejected.append({"field_id": f"{table.field_id}.{cell.column_id}", "reason": "unknown_column"})
                continue
            if not cell.value.strip():
                continue
            ok, value = self._typed(
                column, cell.value, [], field_id=table.field_id, column_id=column.column_id, row_id=row_id
            )
            if ok:
                cells[column.column_id] = value
        return cells

    def row_operation(self, op: RowOperationOut) -> None:
        table = self.schema.field(op.field_id)
        if table is None or table.type != "table":
            self.out.rejected.append({"field_id": op.field_id, "reason": "not_a_table"})
            return
        if op.op == "add_row":
            row_id = new_row_id()
            cells = self._cells(table, op, row_id)
            missing = [c for c in table.columns if c.required and c.column_id not in cells]
            if missing:
                column = missing[0]
                self.out.issues.append(
                    Issue(
                        "missing",
                        table.field_id,
                        f"A new row is missing {column.label.lower()}.",
                        f"What is the {column.label.lower()} of the new row?",
                        column_id=column.column_id,
                    )
                )
                return
            for column in table.columns:
                if column.column_id not in cells and column.default is not None:
                    cells[column.column_id] = column.default
            self.out.row_ops.append(
                {
                    "op": "add_row",
                    "field_id": table.field_id,
                    "row_id": row_id,
                    "value": cells,
                    "evidence": op.evidence[:300],
                }
            )
            return
        row = self._find_row(table, op.row_ref)
        if row is None:
            self.out.issues.append(
                Issue(
                    "invalid",
                    table.field_id,
                    f"No row matches '{op.row_ref}'.",
                    f"Which {table.label.lower()} row did you mean?",
                    [
                        {"value": str(r.get("row_id")), "label": _row_label(table, r)}
                        for r in self.values.get(table.field_id) or []
                        if isinstance(r, dict)
                    ],
                )
            )
            return
        if op.op == "delete_row":
            self.out.row_ops.append(
                {
                    "op": "delete_row",
                    "field_id": table.field_id,
                    "row_id": row["row_id"],
                    "value": {},
                    "evidence": op.evidence[:300],
                }
            )
            return
        cells = self._cells(table, op, row["row_id"])
        if cells:
            self.out.row_ops.append(
                {
                    "op": "update_row",
                    "field_id": table.field_id,
                    "row_id": row["row_id"],
                    "value": cells,
                    "evidence": op.evidence[:300],
                }
            )


def _row_label(table: FieldDefinition, row: dict[str, Any]) -> str:
    for column in table.columns:
        if column.type == "text" and row.get(column.column_id):
            return str(row[column.column_id])
    return str(row.get("row_id"))


def resolve(
    extraction: ExtractionResult,
    schema: FormSchema,
    values: dict[str, Any],
    options: OptionRegistry,
    today: date,
) -> Resolution:
    resolver = _Resolver(schema, values, options, today)
    for candidate in extraction.candidates:
        resolver.candidate(candidate)
    for op in extraction.row_operations:
        resolver.row_operation(op)
    for clear in extraction.clear_fields:
        f = schema.field(clear.field_id)
        if f is None or f.type == "table":
            resolver.out.rejected.append({"field_id": clear.field_id, "reason": "cannot_clear"})
        else:
            resolver.out.clears.append({"field_id": f.field_id, "evidence": clear.evidence[:300]})
    return resolver.out
