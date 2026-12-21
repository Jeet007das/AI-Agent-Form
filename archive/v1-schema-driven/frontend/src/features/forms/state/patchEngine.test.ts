import { patch, schema } from "../../../tests/fixtures";
import { applyPatch, invertPatch, validatePatch } from "./patchEngine";

const values = { activities: [{ row_id: "r_1", activity_name: "Scan", duration_days: 2 }] };

describe("validatePatch", () => {
  it("accepts allow-listed operations on known fields", () => {
    const p = patch([
      { op: "set_field", field_id: "project_name", value: "North", source: "conversation" },
      { op: "set_selection", field_id: "regions", value: ["north_sea"], source: "conversation" },
      {
        op: "add_row",
        field_id: "activities",
        row_id: "r_2",
        value: { activity_name: "Log" },
        source: "conversation",
      },
    ]);
    expect(validatePatch(schema, values, p)).toEqual({ ok: true, problems: [], rejectedOperations: [] });
  });

  it.each([
    [{ op: "set_field", field_id: "is_admin", value: true, source: "conversation" }, "unknown field"],
    [{ op: "set_field", field_id: "project_type", value: "mining", source: "conversation" }, "invalid value"],
    [{ op: "set_field", field_id: "regions", value: ["north_sea"], source: "conversation" }, "set_selection"],
    [
      { op: "update_row", field_id: "activities", row_id: "nope", value: {}, source: "conversation" },
      "does not exist",
    ],
    [
      { op: "add_row", field_id: "activities", row_id: "r_1", value: {}, source: "conversation" },
      "already exists",
    ],
    [
      {
        op: "add_row",
        field_id: "activities",
        row_id: "r_9",
        value: { onclick: "x" },
        source: "conversation",
      },
      "unknown column",
    ],
    [{ op: "eval", field_id: "project_name", value: "alert(1)", source: "conversation" }, "not allowed"],
  ])("rejects %o", (operation, problem) => {
    const result = validatePatch(
      schema,
      values,
      patch([operation as never, { op: "clear_field", field_id: "description", source: "conversation" }]),
    );
    expect(result.ok).toBe(false);
    expect(result.rejectedOperations).toEqual([0]);
    expect(result.problems.join(" ")).toContain(problem);
  });

  it("rejects a patch for another schema version", () => {
    expect(validatePatch(schema, values, patch([], 0, { schema_version: "2.0" })).ok).toBe(false);
  });
});

describe("applyPatch and invertPatch", () => {
  it("applies every operation type without mutating the input", () => {
    const p = patch([
      { op: "set_field", field_id: "project_name", value: "North", source: "conversation" },
      {
        op: "update_row",
        field_id: "activities",
        row_id: "r_1",
        value: { duration_days: 5 },
        source: "conversation",
      },
      {
        op: "add_row",
        field_id: "activities",
        row_id: "r_2",
        value: { activity_name: "Log" },
        source: "conversation",
      },
    ]);
    const next = applyPatch(values, p);
    expect(next).toEqual({
      project_name: "North",
      activities: [
        { row_id: "r_1", activity_name: "Scan", duration_days: 5 },
        { row_id: "r_2", activity_name: "Log" },
      ],
    });
    expect(values.activities[0]!.duration_days).toBe(2);
  });

  it("undo is a new patch that restores the previous values", () => {
    const before = { ...values, project_name: "Old", regions: ["north_sea"] };
    const p = patch([
      { op: "set_field", field_id: "project_name", value: "New", source: "conversation" },
      { op: "set_selection", field_id: "regions", value: ["west_africa"], source: "conversation" },
      { op: "set_field", field_id: "owner", value: "usr_priya_nair", source: "conversation" },
      { op: "delete_row", field_id: "activities", row_id: "r_1", source: "conversation" },
    ]);
    const after = applyPatch(before, p);
    const undone = applyPatch(after, patch(invertPatch(before, p)));
    expect(undone).toEqual({ ...before, owner: null });
  });
});
