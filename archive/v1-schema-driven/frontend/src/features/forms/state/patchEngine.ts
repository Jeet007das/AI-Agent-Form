// The React side of the typed patch protocol. Only the six allow-listed operations exist; anything
// else, or any unknown field/row/column, rejects the whole patch. No eval, no HTML, no callbacks.
import type { FormPatch, FormSchema, FormValues, PatchOperation, TableRow } from "../../../shared/api/types";
import { isEmpty } from "../validation/conditions";
import { validateValue } from "../validation/validate";

const ALLOWED_OPS = new Set([
  "set_field",
  "clear_field",
  "set_selection",
  "add_row",
  "update_row",
  "delete_row",
]);
const ROW_ID = /^[A-Za-z0-9_-]{1,64}$/;

export interface PatchCheck {
  ok: boolean;
  problems: string[];
  rejectedOperations: number[];
}

function rowsOf(values: FormValues, fieldId: string): TableRow[] {
  const rows = values[fieldId];
  return Array.isArray(rows) ? (rows as TableRow[]) : [];
}

export function validatePatch(schema: FormSchema, values: FormValues, patch: FormPatch): PatchCheck {
  const problems: string[] = [];
  const rejected = new Set<number>();
  const reject = (index: number, message: string) => {
    problems.push(`operation ${index}: ${message}`);
    rejected.add(index);
  };
  if (patch.form_id !== schema.form_id || patch.schema_version !== schema.version) {
    return { ok: false, problems: ["patch is for another form or schema version"], rejectedOperations: [] };
  }
  const added = new Set<string>();
  patch.operations.forEach((op: PatchOperation, index) => {
    if (!ALLOWED_OPS.has(op.op)) return reject(index, `operation '${op.op}' is not allowed`);
    const field = schema.fields.find((f) => f.field_id === op.field_id);
    if (!field) return reject(index, `unknown field '${op.field_id}'`);
    const isRowOp = op.op === "add_row" || op.op === "update_row" || op.op === "delete_row";
    if (isRowOp !== (field.type === "table"))
      return reject(index, `${op.op} does not fit a ${field.type} field`);
    switch (op.op) {
      case "set_field":
        if (field.type === "multi_select") return reject(index, "use set_selection for multi-select");
        if (isEmpty(op.value)) return reject(index, "use clear_field to empty a field");
        if (validateValue(field, op.value).length)
          return reject(index, `invalid value for ${field.field_id}`);
        return;
      case "set_selection":
        if (field.type !== "multi_select") return reject(index, "set_selection is only for multi-select");
        if (validateValue(field, op.value).length)
          return reject(index, `invalid selection for ${field.field_id}`);
        return;
      case "clear_field":
        return;
      default: {
        if (!ROW_ID.test(op.row_id)) return reject(index, "invalid row id");
        const exists = rowsOf(values, field.field_id).some((r) => r.row_id === op.row_id);
        if (op.op === "add_row") {
          if (exists || added.has(op.row_id)) return reject(index, "row id already exists");
          added.add(op.row_id);
        } else if (!exists) {
          return reject(index, "row does not exist");
        }
        if (op.op === "add_row" || op.op === "update_row") {
          for (const [key, cell] of Object.entries(op.value)) {
            const column = field.columns?.find((c) => c.column_id === key);
            if (!column) return reject(index, `unknown column '${key}'`);
            if (!isEmpty(cell) && validateValue(column, cell).length)
              return reject(index, `invalid ${column.label}`);
          }
        }
      }
    }
  });
  return { ok: problems.length === 0, problems, rejectedOperations: [...rejected] };
}

export function applyPatch(values: FormValues, patch: FormPatch): FormValues {
  const next: FormValues = structuredClone(values);
  for (const op of patch.operations) {
    switch (op.op) {
      case "set_field":
      case "set_selection":
        next[op.field_id] = structuredClone(op.value);
        break;
      case "clear_field":
        next[op.field_id] = null;
        break;
      case "add_row":
        next[op.field_id] = [
          ...rowsOf(next, op.field_id),
          { row_id: op.row_id, ...structuredClone(op.value) },
        ];
        break;
      case "update_row":
        next[op.field_id] = rowsOf(next, op.field_id).map((r) =>
          r.row_id === op.row_id ? { ...r, ...structuredClone(op.value) } : r,
        );
        break;
      case "delete_row":
        next[op.field_id] = rowsOf(next, op.field_id).filter((r) => r.row_id !== op.row_id);
        break;
    }
  }
  return next;
}

/** Operations that undo `patch`, computed against the values it was applied to. Undo is a new patch. */
export function invertPatch(before: FormValues, patch: FormPatch): PatchOperation[] {
  const inverse: PatchOperation[] = [];
  for (const op of [...patch.operations].reverse()) {
    const previous = before[op.field_id];
    switch (op.op) {
      case "set_field":
      case "set_selection":
      case "clear_field":
        if (isEmpty(previous)) inverse.push({ op: "clear_field", field_id: op.field_id, source: "undo" });
        else if (Array.isArray(previous))
          inverse.push({
            op: "set_selection",
            field_id: op.field_id,
            value: previous as string[],
            source: "undo",
          });
        else inverse.push({ op: "set_field", field_id: op.field_id, value: previous, source: "undo" });
        break;
      case "add_row":
        inverse.push({ op: "delete_row", field_id: op.field_id, row_id: op.row_id, source: "undo" });
        break;
      case "update_row":
      case "delete_row": {
        const row = rowsOf(before, op.field_id).find((r) => r.row_id === op.row_id);
        if (!row) break;
        const { row_id, ...cells } = row;
        if (op.op === "delete_row")
          inverse.push({ op: "add_row", field_id: op.field_id, row_id, value: cells, source: "undo" });
        else {
          const restored = Object.fromEntries(Object.keys(op.value).map((k) => [k, cells[k] ?? null]));
          inverse.push({ op: "update_row", field_id: op.field_id, row_id, value: restored, source: "undo" });
        }
      }
    }
  }
  return inverse;
}

export function touchedFields(patch: Pick<FormPatch, "operations">): string[] {
  return [...new Set(patch.operations.map((op) => op.field_id))];
}
