// Mirror of backend app/form_engine/conditions.py. Allow-listed operators only; never evaluates code.
import type { Condition, FieldDefinition, FormValues } from "../../../shared/api/types";

export function isEmpty(value: unknown): boolean {
  if (value === null || value === undefined || value === "") return true;
  if (Array.isArray(value)) return value.length === 0;
  return typeof value === "object" && Object.keys(value as object).length === 0;
}

export function evaluate(condition: Condition, values: FormValues, depth = 0): boolean {
  if (depth > 6) return false;
  if (condition.all) return condition.all.every((c) => evaluate(c, values, depth + 1));
  if (condition.any) return condition.any.some((c) => evaluate(c, values, depth + 1));
  const current = values[condition.field ?? ""];
  switch (condition.op) {
    case "eq":
      return current === condition.value;
    case "neq":
      return current !== condition.value;
    case "in":
      return Array.isArray(condition.value) && condition.value.includes(current);
    case "not_empty":
      return !isEmpty(current);
    case "empty":
      return isEmpty(current);
    default:
      return false;
  }
}

export function isVisible(field: FieldDefinition, values: FormValues): boolean {
  return !field.visible_when || evaluate(field.visible_when, values);
}

export function isRequired(field: FieldDefinition, values: FormValues): boolean {
  if (!isVisible(field, values)) return false;
  if (field.type === "table") return (field.constraints?.min_rows ?? 0) > 0 || !!field.required;
  if (field.required) return true;
  return !!field.required_when && evaluate(field.required_when, values);
}
