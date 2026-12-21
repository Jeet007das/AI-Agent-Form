// Friendly aliases over the types generated from contracts/openapi.json (npm run gen:api).
import type { components } from "./schema";

type S = components["schemas"];

export type FormSchema = S["FormSchema"];
export type FieldDefinition = S["FieldDefinition"];
export type ColumnDefinition = S["ColumnDefinition"];
export type Condition = S["Condition"];
export type Option = S["Option"];
export type FormPatch = S["FormPatch"];
export type PatchOperation = FormPatch["operations"][number];
export type PatchChange = S["PatchChange"];
export type SessionView = S["SessionView"];
export type Clarification = S["Clarification"];
export type ReviewLine = S["ReviewLine"];
export type ValidationResult = S["ValidationResult"];
export type SubmissionResult = S["SubmissionResult"];
export type MessageView = S["MessageView"];
export type ErrorBody = S["ErrorBody"];
export type SseEventType = S["SseEvent"]["type"];
export type TurnAccepted = S["TurnAccepted"];
export type DraftResponse = S["DraftResponse"];
export type PatchAckRequest = S["PatchAckRequest"];
export type PatchAckResponse = S["PatchAckResponse"];
export type SessionCreated = S["SessionCreated"];

export type FormValues = Record<string, unknown>;
export type TableRow = { row_id: string } & Record<string, unknown>;
