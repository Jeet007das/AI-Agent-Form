// The reusable contract between the assistant and any React form (blueprint section 3).
import type {
  FieldDefinition,
  FormPatch,
  FormSchema,
  FormValues,
  SubmissionResult,
  ValidationResult,
} from "../../../shared/api/types";
import { isEmpty, isRequired } from "../validation/conditions";
import type { DraftSync } from "../state/draftSync";
import type { FormStore } from "../state/FormStore";
import { validatePatch } from "../state/patchEngine";

export type PatchApplyResult =
  | { applied: true; newRevision: number }
  | { applied: false; reason: "stale" | "invalid"; rejectedOperations: number[]; problems: string[] };

export interface FormAssistantAdapter {
  getFormId(): string;
  getSchema(): Promise<FormSchema>;
  getValues(): Promise<FormValues>;
  getRevision(): number;
  applyPatch(patch: FormPatch, expectedRevision: number): Promise<PatchApplyResult>;
  validate(): Promise<ValidationResult>;
  getMissingRequiredFields(): Promise<FieldDefinition[]>;
  submit(idempotencyKey: string): Promise<SubmitResult>;
}

export type SubmitResult = SubmissionResult;

export interface AdapterServer {
  validate(): Promise<ValidationResult>;
  confirm(body: { idempotency_key: string; revision: number }): Promise<SubmissionResult>;
}

export function createReactFormAdapter(
  store: FormStore,
  sync: DraftSync,
  server: AdapterServer,
): FormAssistantAdapter {
  return {
    getFormId: () => store.schema.form_id,
    getSchema: async () => store.schema,
    getValues: async () => structuredClone(store.getState().values),
    getRevision: () => store.getState().revision,

    async applyPatch(patch, expectedRevision) {
      const state = store.getState();
      // Stale if the form moved on, or the user has edits the server hasn't seen yet.
      if (state.revision !== expectedRevision || state.dirtyFieldIds.length > 0) {
        return { applied: false, reason: "stale", rejectedOperations: [], problems: ["form changed"] };
      }
      const check = validatePatch(store.schema, state.values, patch);
      if (!check.ok) {
        return {
          applied: false,
          reason: "invalid",
          rejectedOperations: check.rejectedOperations,
          problems: check.problems,
        };
      }
      store.dispatch({ type: "applyPatch", patch, at: Date.now() });
      return { applied: true, newRevision: expectedRevision + 1 };
    },

    async validate() {
      await sync.flush();
      return server.validate();
    },

    async getMissingRequiredFields() {
      const { values } = store.getState();
      return store.schema.fields.filter((f) => isRequired(f, values) && isEmpty(values[f.field_id]));
    },

    async submit(idempotencyKey) {
      await sync.flush();
      return server.confirm({ idempotency_key: idempotencyKey, revision: store.getState().revision });
    },
  };
}
