// Generic protocol between the browser SDK and the assistant service. These describe *observed controls*
// and *actions*, never a business form: the same contracts work for any form the SDK is mounted on.

export type FieldKind =
  "text" | "textarea" | "number" | "date" | "select" | "radio" | "checkbox" | "multiselect" | "combobox";

export type FieldValue = string | string[] | boolean | null;

export interface OptionDesc {
  id: string;
  label: string;
  detail?: string;
  disabled?: boolean;
}

export interface FieldDescriptor {
  ref: string;
  label: string;
  kind: FieldKind;
  confidence: "high" | "low";
  section?: string;
  description?: string;
  row?: { grid: string; key: string; index: number };
  value: FieldValue;
  value_label?: string | null;
  required: boolean | null;
  enabled: boolean;
  read_only: boolean;
  invalid: boolean;
  options?: OptionDesc[];
  options_truncated?: boolean;
  capabilities: Array<"set" | "select" | "search" | "choose">;
  constraints?: {
    min?: string;
    max?: string;
    step?: string;
    min_length?: number;
    max_length?: number;
    min_query?: number;
  };
  /** Data source the host's widget declares (data-lookup), for the optional server-side lookup provider. */
  lookup?: { source: string; parent?: string };
}

export interface GridDescriptor {
  ref: string;
  label: string;
  /** Column headers as rendered, so values for a not-yet-added row can be described. */
  columns: string[];
  row_count: number;
  can_add_row: boolean;
}

export interface Snapshot {
  revision: string;
  form_label: string;
  fields: FieldDescriptor[];
  grids: GridDescriptor[];
  manual_only: string[];
  busy: boolean;
}

export type Action =
  | { id: string; op: "set_value"; ref: string; value: string | boolean }
  | { id: string; op: "select_option"; ref: string; option_id: string }
  | { id: string; op: "select_many"; ref: string; option_ids: string[] }
  | { id: string; op: "search"; ref: string; query: string }
  | { id: string; op: "choose_result"; ref: string; option_id: string }
  | { id: string; op: "add_row"; grid_ref: string };

export type ActionStatus = "applied" | "failed" | "stale" | "skipped";

export interface ActionResult {
  action_id: string;
  status: ActionStatus;
  code?: string;
  observed?: { value: FieldValue; value_label?: string | null };
  options?: OptionDesc[];
}

export interface TurnSummary {
  applied: Array<{ label: string; value: string }>;
  pending: string[];
  failed: Array<{ label: string; reason: string }>;
  missing_required: string[];
}

export interface Question {
  question_id: string;
  kind: string;
  field_label?: string | null;
  options: OptionDesc[];
}

export interface TurnResponse {
  turn_id: string;
  session_id: string;
  base_revision: string;
  step: number;
  status: "action" | "clarify" | "review" | "done" | "error";
  actions: Action[];
  message: string;
  question?: Question | null;
  summary?: TurnSummary | null;
}

/** A logical control found in the form (a single element, or a group such as radios). */
export interface Control {
  el: HTMLElement;
  adapter: ControlAdapter;
}

export interface DescribeContext {
  root: HTMLElement;
}

export type ControlDescription = Omit<
  FieldDescriptor,
  "ref" | "label" | "confidence" | "section" | "row" | "required" | "enabled" | "read_only" | "invalid" | "description"
> &
  Partial<Pick<FieldDescriptor, "required" | "enabled" | "read_only">>;

/** One adapter per widget family. Reuse across pages; never one per business field. */
export interface ControlAdapter {
  name: string;
  supports(el: HTMLElement): boolean;
  /** Elements inside `el` that this control owns, so they are not described twice. */
  claims?(el: HTMLElement): HTMLElement[];
  describe(el: HTMLElement, ctx: DescribeContext): ControlDescription;
  read(el: HTMLElement): Promise<{ value: FieldValue; value_label?: string | null }>;
  set?(el: HTMLElement, value: FieldValue): Promise<void>;
  search?(el: HTMLElement, query: string, signal?: AbortSignal): Promise<OptionDesc[]>;
  choose?(el: HTMLElement, optionId: string): Promise<void>;
  awaitReady?(el: HTMLElement): Promise<void>;
}

export interface GridRegistration {
  /** Shown to the assistant; take it from the visible grid heading. */
  label: string;
  /** The element that contains the grid's rows (rows carry data-row-key). */
  root: () => HTMLElement | null;
  /** The host's own "add row" handler. Only called after an explicit user request. */
  addRow: () => void | Promise<void>;
}
