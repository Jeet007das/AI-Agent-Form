// Immediate client-side feedback. The backend validation is authoritative; this mirrors its rules.
import type {
  ColumnDefinition,
  FieldDefinition,
  FormSchema,
  FormValues,
  TableRow,
} from "../../../shared/api/types";
import { isEmpty, isRequired, isVisible } from "./conditions";

export interface ClientValidation {
  fieldErrors: Record<string, string[]>;
  rowErrors: Record<string, Record<string, Record<string, string[]>>>;
  missingRequired: string[];
  ruleErrors: Record<string, string[]>;
  valid: boolean;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function decimals(n: number): number {
  const text = String(n);
  return text.includes(".") ? text.split(".")[1]!.length : 0;
}

export function validateValue(def: FieldDefinition | ColumnDefinition, value: unknown): string[] {
  const c = def.constraints ?? {};
  const errors: string[] = [];
  switch (def.type) {
    case "text":
    case "textarea": {
      if (typeof value !== "string") return ["Must be text."];
      if (c.min_length != null && value.trim().length < c.min_length)
        errors.push(`Must be at least ${c.min_length} characters.`);
      if (c.max_length != null && value.length > c.max_length)
        errors.push(`Must be at most ${c.max_length} characters.`);
      break;
    }
    case "number": {
      if (typeof value !== "number" || Number.isNaN(value)) return ["Must be a number."];
      if (c.min != null && value < c.min) errors.push(`Must be at least ${c.min}.`);
      if (c.max != null && value > c.max) errors.push(`Must be at most ${c.max}.`);
      if (c.precision != null && decimals(value) > c.precision)
        errors.push(c.precision === 0 ? "Must be a whole number." : `Use at most ${c.precision} decimals.`);
      break;
    }
    case "date":
      if (typeof value !== "string" || !ISO_DATE.test(value) || Number.isNaN(Date.parse(value)))
        errors.push("Must be a valid date.");
      break;
    case "checkbox":
      if (typeof value !== "boolean") errors.push("Must be true or false.");
      break;
    case "select": {
      const allowed = (def.options ?? []).map((o) => o.value);
      if (typeof value !== "string" || !allowed.includes(value)) errors.push("Choose one of the options.");
      break;
    }
    case "multi_select": {
      const allowed = (def.options ?? []).map((o) => o.value);
      if (!Array.isArray(value) || value.some((v) => !allowed.includes(v as string)))
        return ["Choose from the options."];
      if (c.max_items != null && value.length > c.max_items) errors.push(`Choose at most ${c.max_items}.`);
      break;
    }
    case "autocomplete":
      if (typeof value !== "string") errors.push("Choose someone from the list.");
      break;
  }
  return errors;
}

export function validateRow(table: FieldDefinition, row: TableRow): Record<string, string[]> {
  const errors: Record<string, string[]> = {};
  for (const column of table.columns ?? []) {
    const value = row[column.column_id];
    if (isEmpty(value)) {
      if (column.required) errors[column.column_id] = ["Required."];
      continue;
    }
    const columnErrors = validateValue(column, value);
    if (columnErrors.length) errors[column.column_id] = columnErrors;
  }
  return errors;
}

export function validateValues(schema: FormSchema, values: FormValues): ClientValidation {
  const result: ClientValidation = {
    fieldErrors: {},
    rowErrors: {},
    missingRequired: [],
    ruleErrors: {},
    valid: true,
  };
  for (const field of schema.fields) {
    if (!isVisible(field, values)) continue;
    const value = values[field.field_id];
    if (field.type === "table") {
      const rows = (Array.isArray(value) ? value : []) as TableRow[];
      if (!rows.length && isRequired(field, values)) result.missingRequired.push(field.field_id);
      for (const row of rows) {
        const errors = validateRow(field, row);
        if (Object.keys(errors).length) (result.rowErrors[field.field_id] ??= {})[row.row_id] = errors;
      }
      continue;
    }
    if (isEmpty(value)) {
      if (isRequired(field, values)) result.missingRequired.push(field.field_id);
      continue;
    }
    const errors = validateValue(field, value);
    if (errors.length) result.fieldErrors[field.field_id] = errors;
  }
  for (const rule of schema.rules ?? []) {
    if (rule.kind === "date_compare" && rule.left && rule.right) {
      const left = values[rule.left];
      const right = values[rule.right];
      if (
        typeof left === "string" &&
        typeof right === "string" &&
        ISO_DATE.test(left) &&
        ISO_DATE.test(right)
      ) {
        const ok = {
          gt: left > right,
          gte: left >= right,
          lt: left < right,
          lte: left <= right,
          eq: left === right,
        }[rule.operator ?? "eq"];
        if (!ok) (result.ruleErrors[rule.left] ??= []).push(rule.message);
      }
    }
    if (rule.kind === "table_unique" && rule.table && rule.column) {
      const seen = new Set<string>();
      for (const row of (values[rule.table] as TableRow[] | undefined) ?? []) {
        const cell = row[rule.column];
        if (typeof cell !== "string" || !cell.trim()) continue;
        const key = cell.trim().toLowerCase();
        if (seen.has(key)) {
          (result.ruleErrors[rule.table] ??= []).push(rule.message);
          break;
        }
        seen.add(key);
      }
    }
  }
  result.valid =
    !Object.keys(result.fieldErrors).length &&
    !Object.keys(result.rowErrors).length &&
    !result.missingRequired.length &&
    !Object.keys(result.ruleErrors).length;
  return result;
}
