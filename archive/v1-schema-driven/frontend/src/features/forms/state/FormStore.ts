// A small external store (read synchronously by the adapter, rendered with useSyncExternalStore),
// plus the ordered queue that every server mutation for the draft goes through.
import type { FormSchema } from "../../../shared/api/types";
import { formReducer, initialFormState, type FormAction, type FormUiState } from "./formReducer";

export class FormStore {
  private state: FormUiState;
  private readonly listeners = new Set<() => void>();

  constructor(readonly schema: FormSchema) {
    this.state = initialFormState(schema);
  }

  getState = (): FormUiState => this.state;

  dispatch = (action: FormAction): void => {
    const next = formReducer(this.schema, this.state, action);
    if (next === this.state) return;
    this.state = next;
    for (const listener of this.listeners) listener();
  };

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };
}

/** Runs async server mutations one at a time, in order, so draft saves and patch acks never cross. */
export class MutationQueue {
  private tail: Promise<unknown> = Promise.resolve();

  enqueue<T>(task: () => Promise<T>): Promise<T> {
    const run = this.tail.then(task, task);
    this.tail = run.catch(() => undefined);
    return run;
  }

  idle(): Promise<unknown> {
    return this.tail;
  }
}
