"""Trusted, versioned form schema. Loaded only from server-side contracts, never from clients or the LLM."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FieldType = Literal["text", "textarea", "number", "date", "select", "multi_select", "checkbox", "autocomplete", "table"]
ColumnType = Literal["text", "number", "date", "select", "checkbox"]
ConditionOp = Literal["eq", "neq", "in", "not_empty", "empty"]

ID_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
ROW_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Option(_Strict):
    value: str = Field(min_length=1, max_length=128)
    label: str = Field(min_length=1, max_length=200)


class Constraints(_Strict):
    min_length: int | None = Field(default=None, ge=0)
    max_length: int | None = Field(default=None, ge=1)
    min: float | None = None
    max: float | None = None
    precision: int | None = Field(default=None, ge=0, le=6)
    pattern: str | None = Field(default=None, max_length=500)
    min_items: int | None = Field(default=None, ge=0)
    max_items: int | None = Field(default=None, ge=1)
    min_rows: int | None = Field(default=None, ge=0)
    max_rows: int | None = Field(default=None, ge=1)

    @field_validator("pattern")
    @classmethod
    def _pattern_compiles(cls, value: str | None) -> str | None:
        if value is not None:
            re.compile(value)
        return value


class Condition(_Strict):
    """An allow-listed condition over field ids. Combine with `all`/`any`; never evaluated as code."""

    field: str | None = Field(default=None, pattern=ID_PATTERN)
    op: ConditionOp | None = None
    value: Any = None
    all: list[Condition] | None = None
    any: list[Condition] | None = None

    @model_validator(mode="after")
    def _one_form(self) -> Condition:
        leaf = self.field is not None and self.op is not None
        groups = sum(x is not None for x in (self.all, self.any))
        if leaf == bool(groups) or groups > 1:
            raise ValueError("a condition is either {field, op[, value]} or exactly one of all/any")
        return self

    def referenced_fields(self) -> set[str]:
        if self.field:
            return {self.field}
        children = self.all or self.any or []
        return set().union(*(c.referenced_fields() for c in children)) if children else set()


class ColumnDefinition(_Strict):
    column_id: str = Field(pattern=ID_PATTERN)
    type: ColumnType
    label: str
    required: bool = False
    constraints: Constraints = Constraints()
    options: list[Option] = []
    default: Any = None


class FieldDefinition(_Strict):
    field_id: str = Field(pattern=ID_PATTERN)
    type: FieldType
    label: str
    help: str = ""
    ask: str = ""
    required: bool = False
    constraints: Constraints = Constraints()
    options: list[Option] = []
    option_source: str | None = None
    visible_when: Condition | None = None
    required_when: Condition | None = None
    columns: list[ColumnDefinition] = []
    llm_excluded: bool = False

    @model_validator(mode="after")
    def _shape(self) -> FieldDefinition:
        if self.type in ("select", "multi_select") and not self.options:
            raise ValueError(f"{self.field_id}: select fields need options")
        if self.type == "autocomplete" and not self.option_source:
            raise ValueError(f"{self.field_id}: autocomplete fields need option_source")
        if self.type == "table":
            if not self.columns:
                raise ValueError(f"{self.field_id}: table fields need columns")
            ids = [c.column_id for c in self.columns]
            if len(ids) != len(set(ids)) or "row_id" in ids:
                raise ValueError(f"{self.field_id}: column ids must be unique and not 'row_id'")
        return self

    def column(self, column_id: str) -> ColumnDefinition | None:
        return next((c for c in self.columns if c.column_id == column_id), None)


class Rule(_Strict):
    rule_id: str = Field(pattern=ID_PATTERN)
    kind: Literal["date_compare", "table_unique"]
    message: str
    left: str | None = None
    operator: Literal["gt", "gte", "lt", "lte", "eq"] | None = None
    right: str | None = None
    table: str | None = None
    column: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> Rule:
        if self.kind == "date_compare" and not (self.left and self.operator and self.right):
            raise ValueError(f"{self.rule_id}: date_compare needs left, operator and right")
        if self.kind == "table_unique" and not (self.table and self.column):
            raise ValueError(f"{self.rule_id}: table_unique needs table and column")
        return self

    def fields(self) -> list[str]:
        return [f for f in (self.left, self.right, self.table) if f]


class FormSchema(_Strict):
    form_id: str = Field(pattern=ID_PATTERN)
    version: str = Field(pattern=r"^\d+\.\d+$")
    title: str
    description: str = ""
    fields: list[FieldDefinition]
    rules: list[Rule] = []

    @model_validator(mode="after")
    def _references(self) -> FormSchema:
        ids = [f.field_id for f in self.fields]
        if len(ids) != len(set(ids)):
            raise ValueError("field ids must be unique")
        known = set(ids)
        for f in self.fields:
            for cond in (f.visible_when, f.required_when):
                if cond and not cond.referenced_fields() <= known:
                    raise ValueError(f"{f.field_id}: condition references an unknown field")
        for rule in self.rules:
            if not set(rule.fields()) <= known:
                raise ValueError(f"{rule.rule_id}: rule references an unknown field")
            if rule.kind == "table_unique":
                table = self.field(rule.table or "")
                if table is None or table.type != "table" or table.column(rule.column or "") is None:
                    raise ValueError(f"{rule.rule_id}: table_unique needs a table field and column")
        return self

    def field(self, field_id: str) -> FieldDefinition | None:
        return next((f for f in self.fields if f.field_id == field_id), None)

    def initial_values(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for f in self.fields:
            if f.type == "checkbox":
                values[f.field_id] = False
            elif f.type in ("multi_select", "table"):
                values[f.field_id] = []
        return values
