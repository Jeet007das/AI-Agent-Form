// One reducer for manual edits and assistant patches, so both share the same values and revision.
import type { FormPatch, FormSchema, FormValues, PatchOperation, TableRow } from "../../../shared/api/types";
import { validateValues, type ClientValidation } from "../validation/validate";
import { applyPatch, touchedFields } from "./patchEngine";

export type FormUiState = {
  formId: string;
  /** Last revision confirmed by the server. */
  revision: number;
  values: FormValues;
  fieldErrors: Record<string, string[]>;
  validation: ClientValidation;
  /** Fields edited by hand and not yet saved to the server. */
  dirtyFieldIds: string[];
  editVersion: number;
  pendingPatch?: FormPatch;
  submitting: boolean;
  /** field_id -> time it was last changed by the assistant (drives the highlight). */
  highlighted: Record<string, number>;
  readOnly: boolean;
};

export type FormAction =
  | { type: "load"; revision: number; values: FormValues; readOnly?: boolean }
  | { type: "edit"; fieldId: string; value: unknown }
  | { type: "addRow"; fieldId: string; row: TableRow }
  | { type: "updateCell"; fieldId: string; rowId: string; columnId: string; value: unknown }
  | { type: "deleteRow"; fieldId: string; rowId: string }
  | { type: "applyPatch"; patch: FormPatch; at: number }
  | { type: "applyLocalOperations"; operations: PatchOperation[] }
  | { type: "synced"; revision: number; editVersion: number }
  | { type: "setPendingPatch"; patch?: FormPatch }
  | { type: "clearHighlight"; fieldIds: string[] }
  | { type: "setSubmitting"; value: boolean }
  | { type: "setReadOnly"; value: boolean };

export function initialFormState(schema: FormSchema): FormUiState {
  const values: FormValues = {};
  return withValidation(schema, {
    formId: schema.form_id,
    revision: 0,
    values,
    fieldErrors: {},
    validation: validateValues(schema, values),
    dirtyFieldIds: [],
    editVersion: 0,
    submitting: false,
    highlighted: {},
    readOnly: false,
  });
}

function withValidation(schema: FormSchema, state: FormUiState): FormUiState {
  const validation = validateValues(schema, state.values);
  const fieldErrors = { ...validation.fieldErrors };
  for (const [fieldId, messages] of Object.entries(validation.ruleErrors)) {
    fieldErrors[fieldId] = [...(fieldErrors[fieldId] ?? []), ...messages];
  }
  return { ...state, validation, fieldErrors };
}

function manualEdit(
  schema: FormSchema,
  state: FormUiState,
  fieldId: string,
  values: FormValues,
): FormUiState {
  if (state.readOnly) return state;
  const dirty = state.dirtyFieldIds.includes(fieldId)
    ? state.dirtyFieldIds
    : [...state.dirtyFieldIds, fieldId];
  const highlighted = { ...state.highlighted };
  delete highlighted[fieldId];
  return withValidation(schema, {
    ...state,
    values,
    dirtyFieldIds: dirty,
    editVersion: state.editVersion + 1,
    highlighted,
  });
}

function rows(values: FormValues, fieldId: string): TableRow[] {
  const value = values[fieldId];
  return Array.isArray(value) ? (value as TableRow[]) : [];
}

export function formReducer(schema: FormSchema, state: FormUiState, action: FormAction): FormUiState {
  switch (action.type) {
    case "load":
      return withValidation(schema, {
        ...state,
        revision: action.revision,
        values: action.values,
        dirtyFieldIds: [],
        pendingPatch: undefined,
        readOnly: action.readOnly ?? state.readOnly,
      });
    case "edit":
      return manualEdit(schema, state, action.fieldId, { ...state.values, [action.fieldId]: action.value });
    case "addRow":
      return manualEdit(schema, state, action.fieldId, {
        ...state.values,
        [action.fieldId]: [...rows(state.values, action.fieldId), action.row],
      });
    case "updateCell":
      return manualEdit(schema, state, action.fieldId, {
        ...state.values,
        [action.fieldId]: rows(state.values, action.fieldId).map((r) =>
          r.row_id === action.rowId ? { ...r, [action.columnId]: action.value } : r,
        ),
      });
    case "deleteRow":
      return manualEdit(schema, state, action.fieldId, {
        ...state.values,
        [action.fieldId]: rows(state.values, action.fieldId).filter((r) => r.row_id !== action.rowId),
      });
    case "applyPatch": {
      const highlighted = { ...state.highlighted };
      for (const fieldId of touchedFields(action.patch)) highlighted[fieldId] = action.at;
      return withValidation(schema, {
        ...state,
        values: applyPatch(state.values, action.patch),
        revision: action.patch.base_revision + 1,
        pendingPatch: undefined,
        highlighted,
      });
    }
    case "applyLocalOperations": {
      // Undo: the inverse operations are applied as a manual edit and saved like one.
      const pseudo = { operations: action.operations } as FormPatch;
      const values = applyPatch(state.values, pseudo);
      const dirty = [...new Set([...state.dirtyFieldIds, ...touchedFields(pseudo)])];
      return withValidation(schema, {
        ...state,
        values,
        dirtyFieldIds: dirty,
        editVersion: state.editVersion + 1,
      });
    }
    case "synced":
      return {
        ...state,
        revision: action.revision,
        dirtyFieldIds: action.editVersion === state.editVersion ? [] : state.dirtyFieldIds,
      };
    case "setPendingPatch":
      return { ...state, pendingPatch: action.patch };
    case "clearHighlight": {
      const highlighted = { ...state.highlighted };
      for (const fieldId of action.fieldIds) delete highlighted[fieldId];
      return { ...state, highlighted };
    }
    case "setSubmitting":
      return { ...state, submitting: action.value };
    case "setReadOnly":
      return { ...state, readOnly: action.value };
  }
}
