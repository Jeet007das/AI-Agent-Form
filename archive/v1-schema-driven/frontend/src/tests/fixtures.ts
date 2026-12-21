import type { FormPatch, FormSchema } from "../shared/api/types";
import schemaJson from "../../../contracts/forms/project_setup.v1.json";

// The same trusted contract the backend loads.
export const schema = schemaJson as unknown as FormSchema;

export function patch(
  operations: FormPatch["operations"],
  base = 0,
  extra: Partial<FormPatch> = {},
): FormPatch {
  return {
    patch_id: "p-1",
    form_id: "project_setup",
    schema_version: "1.0",
    base_revision: base,
    operations,
    requires_confirmation: false,
    summary: [],
    ...extra,
  };
}
