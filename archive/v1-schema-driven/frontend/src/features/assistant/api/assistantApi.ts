import type {
  DraftResponse,
  FormSchema,
  FormValues,
  Option,
  PatchAckRequest,
  PatchAckResponse,
  SessionCreated,
  SessionView,
  SubmissionResult,
  TurnAccepted,
  ValidationResult,
} from "../../../shared/api/types";
import { request } from "../../../shared/lib/apiClient";

const v1 = "/api/v1";
const enc = encodeURIComponent;

export const assistantApi = {
  getSchema: (formId: string) => request<FormSchema>("GET", `${v1}/forms/${enc(formId)}/schema`),
  createSession: (formId: string) => request<SessionCreated>("POST", `${v1}/sessions`, { form_id: formId }),
  getSession: (id: string) => request<SessionView>("GET", `${v1}/sessions/${enc(id)}`),
  sendTurn: (
    id: string,
    body: {
      message: string;
      client_message_id: string;
      selected_option?: { clarification_id: string; value: string };
    },
    signal?: AbortSignal,
  ) => request<TurnAccepted>("POST", `${v1}/sessions/${enc(id)}/turns`, body, { signal }),
  ackPatch: (id: string, body: PatchAckRequest) =>
    request<PatchAckResponse>("POST", `${v1}/sessions/${enc(id)}/patch-ack`, body),
  saveDraft: (id: string, body: { base_revision: number; values: FormValues }) =>
    request<DraftResponse>("PUT", `${v1}/sessions/${enc(id)}/draft`, body),
  validate: (id: string) => request<ValidationResult>("POST", `${v1}/sessions/${enc(id)}/validate`),
  confirm: (id: string, body: { idempotency_key: string; revision: number }) =>
    request<SubmissionResult>("POST", `${v1}/sessions/${enc(id)}/confirm`, body),
  searchOptions: (
    formId: string,
    fieldId: string,
    params: { q?: string; value?: string },
    signal?: AbortSignal,
  ) => {
    const query = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v !== undefined) as [string, string][],
    );
    return request<Option[]>(
      "GET",
      `${v1}/forms/${enc(formId)}/options/${enc(fieldId)}?${query}`,
      undefined,
      { signal },
    );
  },
};

export type AssistantApi = typeof assistantApi;
