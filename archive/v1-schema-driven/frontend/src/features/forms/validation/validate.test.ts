import { schema } from "../../../tests/fixtures";
import { isRequired, isVisible } from "./conditions";
import { validateValues } from "./validate";

const complete = {
  project_name: "North Field Survey",
  start_date: "2027-01-10",
  end_date: "2027-02-10",
  project_type: "survey",
  requires_approval: false,
  activities: [{ row_id: "r_1", activity_name: "Scan", duration_days: 5 }],
};

const field = (id: string) => schema.fields.find((f) => f.field_id === id)!;

describe("client validation mirrors the server rules", () => {
  it("passes a complete form", () => {
    expect(validateValues(schema, complete).valid).toBe(true);
  });

  it("lists every missing required field", () => {
    expect(validateValues(schema, {}).missingRequired).toEqual([
      "project_name",
      "start_date",
      "end_date",
      "project_type",
      "activities",
    ]);
  });

  it("conditional fields appear and become required", () => {
    const drilling = { ...complete, project_type: "drilling", requires_approval: true };
    expect(isVisible(field("drilling_depth_m"), complete)).toBe(false);
    expect(isRequired(field("drilling_depth_m"), drilling)).toBe(true);
    expect(validateValues(schema, drilling).missingRequired).toEqual([
      "drilling_depth_m",
      "approval_justification",
    ]);
  });

  it("checks date order, uniqueness and constraints", () => {
    const result = validateValues(schema, {
      ...complete,
      project_name: "ab",
      end_date: "2027-01-01",
      activities: [
        { row_id: "r_1", activity_name: "Scan", duration_days: 2.5 },
        { row_id: "r_2", activity_name: "scan" },
      ],
    });
    expect(result.fieldErrors.project_name).toEqual(["Must be at least 3 characters."]);
    expect(result.ruleErrors.end_date).toEqual(["The end date must be on or after the start date."]);
    expect(result.ruleErrors.activities).toEqual(["Each activity needs a different name."]);
    expect(result.rowErrors.activities!.r_1!.duration_days).toEqual(["Must be a whole number."]);
  });
});
