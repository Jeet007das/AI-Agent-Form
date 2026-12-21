"""Typed patch protocol: build, allow-list validation (atomic), application, confirmation rules."""

from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.form_engine.options import OptionRegistry
from app.form_engine.patch import FormPatch, apply_patch, build_patch, validate_patch
from app.form_engine.registry import FormRegistry
from app.form_engine.schema import FormSchema


@pytest.fixture(scope="module")
def schema() -> FormSchema:
    return FormRegistry.load(get_settings().contracts_dir).latest("project_setup")


@pytest.fixture(scope="module")
def options() -> OptionRegistry:
    return OptionRegistry.load(get_settings().contracts_dir)


def patch_of(ops: list[dict], base: int = 0) -> FormPatch:
    return FormPatch.model_validate(
        {
            "patch_id": "p",
            "form_id": "project_setup",
            "schema_version": "1.0",
            "base_revision": base,
            "operations": ops,
        }
    )


def test_build_patch_fills_empty_fields_without_confirmation(schema, options) -> None:
    accepted = {
        "values": [
            {"field_id": "project_name", "value": "North"},
            {"field_id": "regions", "value": ["north_sea"]},
        ],
        "row_ops": [{"op": "add_row", "field_id": "activities", "row_id": "r_new", "value": {"activity_name": "Scan"}}],
        "clears": [],
    }
    patch = build_patch(schema, schema.initial_values(), 3, accepted, options)
    assert patch is not None
    assert [o.op for o in patch.operations] == ["set_field", "set_selection", "add_row"]
    assert patch.base_revision == 3 and not patch.requires_confirmation
    assert patch.summary[1].after_display == "North Sea"


def test_overwrite_and_delete_require_confirmation(schema, options) -> None:
    values = {"project_name": "Old", "activities": [{"row_id": "r_1", "activity_name": "Scan"}]}
    overwrite = build_patch(
        schema,
        values,
        1,
        {"values": [{"field_id": "project_name", "value": "New"}], "row_ops": [], "clears": []},
        options,
    )
    assert overwrite is not None and overwrite.requires_confirmation and overwrite.summary[0].overwrite
    delete = build_patch(
        schema,
        values,
        1,
        {
            "values": [],
            "clears": [],
            "row_ops": [{"op": "delete_row", "field_id": "activities", "row_id": "r_1", "value": {}}],
        },
        options,
    )
    assert delete is not None and delete.requires_confirmation and delete.summary[0].destructive


def test_unchanged_values_produce_no_patch(schema, options) -> None:
    values = {"project_name": "Same"}
    assert (
        build_patch(
            schema,
            values,
            0,
            {"values": [{"field_id": "project_name", "value": "Same"}], "row_ops": [], "clears": []},
            options,
        )
        is None
    )


@pytest.mark.parametrize(
    ("op", "problem"),
    [
        ({"op": "set_field", "field_id": "not_a_field", "value": "x"}, "unknown field"),
        ({"op": "set_field", "field_id": "regions", "value": ["north_sea"]}, "use set_selection"),
        ({"op": "set_selection", "field_id": "project_type", "value": ["survey"]}, "only for multi-select"),
        (
            {"op": "set_field", "field_id": "project_type", "value": "mining"},
            "not one of the allowed options",
        ),
        ({"op": "add_row", "field_id": "project_name", "row_id": "r_9", "value": {}}, "does not fit"),
        (
            {
                "op": "update_row",
                "field_id": "activities",
                "row_id": "r_missing",
                "value": {"duration_days": 2},
            },
            "row does not exist",
        ),
        (
            {"op": "add_row", "field_id": "activities", "row_id": "r_1", "value": {"activity_name": "Dup"}},
            "row id already exists",
        ),
        (
            {
                "op": "add_row",
                "field_id": "activities",
                "row_id": "r_2",
                "value": {"activity_name": "X", "evil": 1},
            },
            "unknown column",
        ),
        ({"op": "set_field", "field_id": "project_name", "value": ""}, "use clear_field"),
    ],
)
def test_validate_patch_rejects(schema, options, op, problem) -> None:
    values = {"activities": [{"row_id": "r_1", "activity_name": "Scan"}]}
    problems = validate_patch(schema, values, patch_of([op]), options)
    assert any(problem in p for p in problems), problems


def test_unknown_operation_cannot_be_parsed() -> None:
    with pytest.raises(ValueError):
        patch_of([{"op": "run_script", "field_id": "project_name", "value": "alert(1)"}])


def test_whole_patch_rejected_when_one_operation_is_bad(schema, options) -> None:
    patch = patch_of(
        [
            {"op": "set_field", "field_id": "project_name", "value": "Good name"},
            {"op": "set_field", "field_id": "project_type", "value": "mining"},
        ]
    )
    assert validate_patch(schema, {}, patch, options)


def test_apply_patch(schema) -> None:
    values = {
        "project_name": "Old",
        "activities": [{"row_id": "r_1", "activity_name": "Scan", "duration_days": 1}],
    }
    patch = patch_of(
        [
            {"op": "set_field", "field_id": "project_name", "value": "New"},
            {"op": "update_row", "field_id": "activities", "row_id": "r_1", "value": {"duration_days": 4}},
            {"op": "add_row", "field_id": "activities", "row_id": "r_2", "value": {"activity_name": "Log"}},
            {"op": "clear_field", "field_id": "description"},
        ]
    )
    result = apply_patch(values, patch)
    assert result["project_name"] == "New" and result["description"] is None
    assert result["activities"] == [
        {"row_id": "r_1", "activity_name": "Scan", "duration_days": 4},
        {"row_id": "r_2", "activity_name": "Log"},
    ]
    assert values["project_name"] == "Old", "apply_patch must not mutate its input"
    deleted = apply_patch(result, patch_of([{"op": "delete_row", "field_id": "activities", "row_id": "r_1"}]))
    assert [r["row_id"] for r in deleted["activities"]] == ["r_2"]
