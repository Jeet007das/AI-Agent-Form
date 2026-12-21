"""Schema, validators, resolver, acceptance and clarification choice: no database, no LLM."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.config import get_settings
from app.form_engine.acceptance import accept_candidates, choose_clarification
from app.form_engine.conditions import is_required, is_visible
from app.form_engine.options import OptionRegistry
from app.form_engine.registry import FormRegistry
from app.form_engine.resolver import parse_dates, parse_number, resolve
from app.form_engine.schema import FormSchema
from app.form_engine.validators import check_draft_shape, submission_payload, validate_draft
from app.llm.models import CandidateOut, CellOut, ExtractionResult, RowOperationOut

TODAY = date(2026, 12, 20)


@pytest.fixture(scope="module")
def schema() -> FormSchema:
    return FormRegistry.load(get_settings().contracts_dir).latest("project_setup")


@pytest.fixture(scope="module")
def options() -> OptionRegistry:
    return OptionRegistry.load(get_settings().contracts_dir)


def complete_values() -> dict:
    return {
        "project_name": "North Field Survey",
        "start_date": "2027-01-10",
        "end_date": "2027-02-10",
        "project_type": "survey",
        "regions": ["north_sea"],
        "requires_approval": False,
        "activities": [{"row_id": "r_1", "activity_name": "Seismic scan", "duration_days": 5, "status": "planned"}],
    }


def extraction(**kwargs) -> ExtractionResult:
    return ExtractionResult(intent="fill_form", **kwargs)


def test_schema_rejects_unknown_rule_field() -> None:
    with pytest.raises(ValueError):
        FormSchema.model_validate(
            {
                "form_id": "f",
                "version": "1.0",
                "title": "F",
                "fields": [{"field_id": "a", "type": "date", "label": "A"}],
                "rules": [
                    {
                        "rule_id": "r",
                        "kind": "date_compare",
                        "left": "a",
                        "operator": "gte",
                        "right": "zzz",
                        "message": "m",
                    }
                ],
            }
        )


def test_complete_draft_is_valid(schema, options) -> None:
    report = validate_draft(schema, complete_values(), options)
    assert report.valid, report.to_dict()


def test_missing_required_fields_are_all_detected(schema, options) -> None:
    report = validate_draft(schema, schema.initial_values(), options)
    assert report.missing_required == ["project_name", "start_date", "end_date", "project_type", "activities"]


def test_conditional_fields_become_required(schema, options) -> None:
    values = complete_values() | {"project_type": "drilling", "requires_approval": True}
    depth = schema.field("drilling_depth_m")
    assert is_visible(depth, values) and is_required(depth, values)
    report = validate_draft(schema, values, options)
    assert report.missing_required == ["drilling_depth_m", "approval_justification"]
    survey = complete_values()
    assert not is_visible(depth, survey)
    assert "drilling_depth_m" not in submission_payload(schema, survey | {"drilling_depth_m": 900})


def test_cross_field_and_table_rules(schema, options) -> None:
    values = complete_values() | {"end_date": "2027-01-01"}
    values["activities"] = values["activities"] * 2
    values["activities"][1] = {**values["activities"][1], "row_id": "r_2", "activity_name": "seismic SCAN"}
    report = validate_draft(schema, values, options)
    assert {v["rule_id"] for v in report.rule_violations} == {"date_order", "unique_activity_names"}


def test_field_constraints(schema, options) -> None:
    values = complete_values() | {"project_name": "ab", "project_type": "mining", "regions": ["mars"]}
    values["activities"] = [{"row_id": "r_1", "activity_name": "Scan", "duration_days": 2.5}]
    report = validate_draft(schema, values, options)
    assert set(report.field_errors) == {"project_name", "project_type", "regions"}
    assert report.row_errors["activities"]["r_1"]["duration_days"] == ["Must be a whole number."]


def test_draft_shape_rejects_unknown_fields_and_bad_rows(schema) -> None:
    assert check_draft_shape(schema, {"project_name": "x", "is_admin": True}, 200) == ["Unknown field 'is_admin'."]
    assert check_draft_shape(schema, {"activities": [{"activity_name": "x"}]}, 200)
    assert check_draft_shape(schema, complete_values(), 200) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2027-01-10", [date(2027, 1, 10)]),
        ("03/04/2027", [date(2027, 3, 4), date(2027, 4, 3)]),
        ("25/04/2027", [date(2027, 4, 25)]),
        ("10 January 2027", [date(2027, 1, 10)]),
        ("not a date", []),
    ],
)
def test_parse_dates(text, expected) -> None:
    assert parse_dates(text, TODAY) == expected


def test_parse_number() -> None:
    assert parse_number("5 days") == 5
    assert parse_number("1,200") == 1200
    assert parse_number("2.5") == 2.5
    assert parse_number("five") is None


def test_resolver_maps_labels_and_flags_ambiguity(schema, options) -> None:
    result = resolve(
        extraction(
            candidates=[
                CandidateOut(field_id="project_type", value="Survey"),
                CandidateOut(field_id="regions", values=["North Sea", "west africa"]),
                CandidateOut(field_id="owner", value="Priya"),
                CandidateOut(field_id="start_date", value="03/04/2027"),
                CandidateOut(field_id="end_date", value="Alex"),
            ]
        ),
        schema,
        {},
        options,
        TODAY,
    )
    values = {v["field_id"]: v["value"] for v in result.values}
    assert values == {
        "project_type": "survey",
        "regions": ["north_sea", "west_africa"],
        "owner": "usr_priya_nair",
    }
    kinds = {i.field_id: i.kind for i in result.issues}
    assert kinds == {"start_date": "ambiguous", "end_date": "invalid"}


def test_resolver_owner_ambiguity_offers_both(schema, options) -> None:
    result = resolve(extraction(candidates=[CandidateOut(field_id="owner", value="Alex")]), schema, {}, options, TODAY)
    assert [o["value"] for o in result.issues[0].options] == ["usr_alex_chen", "usr_alex_morgan"]


def test_resolver_rejects_unknown_fields_and_invented_options(schema, options) -> None:
    result = resolve(
        extraction(
            candidates=[
                CandidateOut(field_id="admin_override", value="true"),
                CandidateOut(field_id="activities", value="x"),
                CandidateOut(field_id="project_type", value="mining"),
            ],
            row_operations=[RowOperationOut(op="add_row", field_id="project_name", cells=[])],
        ),
        schema,
        {},
        options,
        TODAY,
    )
    assert {r["reason"] for r in result.rejected} == {
        "unknown_field",
        "tables_need_row_operations",
        "not_a_table",
    }
    assert result.values == []
    assert result.issues[0].kind == "invalid" and result.issues[0].options


def test_resolver_rows(schema, options) -> None:
    existing = {"activities": [{"row_id": "r_1", "activity_name": "Seismic scan", "duration_days": 5}]}
    result = resolve(
        extraction(
            row_operations=[
                RowOperationOut(
                    op="add_row",
                    field_id="activities",
                    cells=[
                        CellOut(column_id="activity_name", value="Logging"),
                        CellOut(column_id="duration_days", value="3"),
                    ],
                ),
                RowOperationOut(
                    op="update_row",
                    field_id="activities",
                    row_ref="seismic scan",
                    cells=[CellOut(column_id="duration_days", value="7 days")],
                ),
                RowOperationOut(
                    op="add_row", field_id="activities", cells=[CellOut(column_id="duration_days", value="2")]
                ),
                RowOperationOut(op="delete_row", field_id="activities", row_ref="does not exist"),
            ]
        ),
        schema,
        existing,
        options,
        TODAY,
    )
    ops = [(o["op"], o["value"]) for o in result.row_ops]
    assert ops[0] == ("add_row", {"activity_name": "Logging", "duration_days": 3, "status": "planned"})
    assert ops[1] == ("update_row", {"duration_days": 7})
    assert [i.kind for i in result.issues] == ["missing", "invalid"]


def test_accept_drops_candidates_that_break_a_rule(schema, options) -> None:
    resolution = resolve(
        extraction(
            candidates=[
                CandidateOut(field_id="project_name", value="North Field Survey"),
                CandidateOut(field_id="start_date", value="2027-03-01"),
                CandidateOut(field_id="end_date", value="2027-02-01"),
            ]
        ),
        schema,
        {},
        options,
        TODAY,
    )
    accepted, issues = accept_candidates(schema, {}, resolution, options)
    assert [v["field_id"] for v in accepted["values"]] == ["project_name"]
    assert issues[0].kind == "rule"


def test_clarification_priority(schema, options) -> None:
    values = schema.initial_values()
    report = validate_draft(schema, values, options)
    first = choose_clarification(schema, values, [], report, options)
    assert first is not None and first["field_id"] == "project_name" and first["kind"] == "missing"
    turn_issue = {
        "kind": "ambiguous",
        "field_id": "start_date",
        "question": "Which?",
        "options": [],
        "message": "",
    }
    chosen = choose_clarification(schema, values, [turn_issue], report, options)
    assert chosen is not None and chosen["field_id"] == "start_date"
    assert (
        choose_clarification(schema, complete_values(), [], validate_draft(schema, complete_values(), options), options)
        is None
    )
