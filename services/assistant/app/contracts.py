"""Generic protocol contracts (extra=forbid, bounded). They describe observed controls and actions,
never a business form."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Kind = Literal["text", "textarea", "number", "date", "select", "radio", "checkbox", "multiselect", "combobox"]
Value = str | list[str] | bool | None
Short = Annotated[str, Field(max_length=200)]
Ref = Annotated[str, Field(pattern=r"^[fg]\d{1,6}$")]
Id = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OptionDesc(_Strict):
    id: Annotated[str, Field(max_length=200)]
    label: Short
    detail: Short | None = None
    disabled: bool | None = None


class RowRef(_Strict):
    grid: Short
    key: Annotated[str, Field(max_length=64)]
    index: int = Field(ge=0, le=10_000)


class Constraints(_Strict):
    min: Annotated[str, Field(max_length=32)] | None = None
    max: Annotated[str, Field(max_length=32)] | None = None
    step: Annotated[str, Field(max_length=32)] | None = None
    min_length: int | None = None
    max_length: int | None = None
    min_query: int | None = None


class LookupRef(_Strict):
    """A data source the host's own widget declares (data-lookup), plus its current parent scope. A hint for the
    optional lookup provider; only allowlisted sources are ever queried."""

    source: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
    parent: Annotated[str, Field(max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")] | None = None


class FieldDescriptor(_Strict):
    ref: Ref
    label: Annotated[str, Field(min_length=1, max_length=120)]
    kind: Kind
    confidence: Literal["high", "low"]
    section: Short | None = None
    description: Annotated[str, Field(max_length=200)] | None = None
    row: RowRef | None = None
    value: Value = None
    value_label: Annotated[str, Field(max_length=500)] | None = None
    required: bool | None = None
    enabled: bool = True
    read_only: bool = False
    invalid: bool = False
    options: Annotated[list[OptionDesc], Field(max_length=60)] | None = None
    options_truncated: bool | None = None
    capabilities: Annotated[list[Literal["set", "select", "search", "choose"]], Field(max_length=4)]
    constraints: Constraints | None = None
    lookup: LookupRef | None = None


class GridDescriptor(_Strict):
    ref: Ref
    label: Short
    columns: Annotated[list[Short], Field(max_length=20)] = []
    row_count: int = Field(ge=0, le=10_000)
    can_add_row: bool


class Snapshot(_Strict):
    revision: Annotated[str, Field(max_length=64)]
    form_label: Short = ""
    fields: Annotated[list[FieldDescriptor], Field(max_length=150)]
    grids: Annotated[list[GridDescriptor], Field(max_length=10)] = []
    manual_only: Annotated[list[Short], Field(max_length=20)] = []
    busy: bool = False


class _Action(_Strict):
    id: Id


class SetValue(_Action):
    op: Literal["set_value"] = "set_value"
    ref: Ref
    value: Annotated[str, Field(max_length=2000)] | bool


class SelectOption(_Action):
    op: Literal["select_option"] = "select_option"
    ref: Ref
    option_id: Annotated[str, Field(max_length=200)]


class SelectMany(_Action):
    op: Literal["select_many"] = "select_many"
    ref: Ref
    option_ids: Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=60)]


class Search(_Action):
    op: Literal["search"] = "search"
    ref: Ref
    query: Annotated[str, Field(min_length=1, max_length=80)]


class ChooseResult(_Action):
    op: Literal["choose_result"] = "choose_result"
    ref: Ref
    option_id: Annotated[str, Field(max_length=200)]


class AddRow(_Action):
    op: Literal["add_row"] = "add_row"
    grid_ref: Ref


Action = Annotated[SetValue | SelectOption | SelectMany | Search | ChooseResult | AddRow, Field(discriminator="op")]


class Observed(_Strict):
    value: Value = None
    value_label: Annotated[str, Field(max_length=500)] | None = None


class ActionResult(_Strict):
    action_id: Id
    status: Literal["applied", "failed", "stale", "skipped"]
    code: Annotated[str, Field(max_length=60)] | None = None
    observed: Observed | None = None
    options: Annotated[list[OptionDesc], Field(max_length=50)] | None = None


class Choice(_Strict):
    question_id: Id
    option_id: Annotated[str, Field(max_length=200)]


class TurnRequest(_Strict):
    session_id: Id | None = None
    request_id: Id
    message: Annotated[str, Field(min_length=1, max_length=4000)]
    choice: Choice | None = None
    snapshot: Snapshot


class ResultRequest(_Strict):
    session_id: Id
    request_id: Id
    step: int = Field(ge=1, le=100)
    results: Annotated[list[ActionResult], Field(max_length=20)]
    snapshot: Snapshot


class Question(BaseModel):
    question_id: str
    kind: str
    field_label: str | None = None
    options: list[OptionDesc] = []


class Summary(BaseModel):
    applied: list[dict[str, str]] = []
    pending: list[str] = []
    failed: list[dict[str, str]] = []
    missing_required: list[str] = []


class TurnResponse(BaseModel):
    turn_id: str
    session_id: str
    base_revision: str
    step: int
    status: Literal["action", "clarify", "review", "done", "error"]
    actions: list[Action] = []
    message: str = ""
    question: Question | None = None
    summary: Summary | None = None
