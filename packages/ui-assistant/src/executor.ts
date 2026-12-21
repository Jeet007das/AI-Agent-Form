// Applies a small batch of typed actions through the adapters, then reads the host's state back.
// Nothing is reported as applied unless the control actually holds the value afterwards.
import { sleep } from "./dom";
import type { Registry } from "./registry";
import type { Action, ActionResult, FieldValue } from "./types";

const MAX_ACTIONS_PER_BATCH = 12;

/** Waits until the host has finished reacting: no aria-busy and no DOM changes for a short quiet period. */
export async function settle(root: HTMLElement, quietMs = 150, timeoutMs = 6000): Promise<void> {
  const started = Date.now();
  let lastChange = Date.now();
  const observer = new MutationObserver(() => {
    lastChange = Date.now();
  });
  observer.observe(root, { subtree: true, childList: true, attributes: true });
  try {
    await sleep(20);
    while (Date.now() - started < timeoutMs) {
      const busy = root.querySelector('[aria-busy="true"]') !== null;
      if (!busy && Date.now() - lastChange >= quietMs) return;
      await sleep(30);
    }
  } finally {
    observer.disconnect();
  }
}

function same(a: FieldValue, b: FieldValue): boolean {
  if (Array.isArray(a) || Array.isArray(b)) {
    const x = [...(Array.isArray(a) ? a : [])].sort();
    const y = [...(Array.isArray(b) ? b : [])].sort();
    return x.length === y.length && x.every((v, i) => v === y[i]);
  }
  if (typeof a === "string" && typeof b === "string") return a.trim() === b.trim();
  return a === b;
}

export class Executor {
  private readonly done = new Map<string, ActionResult>();

  constructor(private readonly registry: Registry) {}

  async run(actions: Action[], baseRevision: string, signal?: AbortSignal): Promise<ActionResult[]> {
    this.registry.flush();
    if (this.registry.revision !== baseRevision) {
      // The form changed after the snapshot the plan was made for (for example a manual edit).
      return actions.map((a) => ({ action_id: a.id, status: "stale", code: "REVISION_CHANGED" }));
    }
    let userEdited = false;
    const onUserEdit = (event: Event) => {
      if (event.isTrusted) userEdited = true;
    };
    this.registry.root.addEventListener("input", onUserEdit, true);
    this.registry.root.addEventListener("change", onUserEdit, true);
    const results: ActionResult[] = [];
    try {
      for (const action of actions.slice(0, MAX_ACTIONS_PER_BATCH)) {
        const previous = this.done.get(action.id);
        if (previous) {
          results.push(previous); // replayed action: report the original outcome, never apply twice
          continue;
        }
        if (signal?.aborted || userEdited) {
          results.push({ action_id: action.id, status: "stale", code: userEdited ? "USER_EDITED" : "ABORTED" });
          continue;
        }
        const result = await this.apply(action, signal);
        this.done.set(action.id, result);
        results.push(result);
      }
      for (const action of actions.slice(MAX_ACTIONS_PER_BATCH)) {
        results.push({ action_id: action.id, status: "skipped", code: "BATCH_LIMIT" });
      }
    } finally {
      this.registry.root.removeEventListener("input", onUserEdit, true);
      this.registry.root.removeEventListener("change", onUserEdit, true);
    }
    return results;
  }

  private async apply(action: Action, signal?: AbortSignal): Promise<ActionResult> {
    const fail = (code: string): ActionResult => ({ action_id: action.id, status: "failed", code });
    if (action.op === "add_row") {
      const grid = this.registry.grid(action.grid_ref);
      if (!grid) return fail("UNKNOWN_GRID");
      const before = grid.root()?.querySelectorAll("[data-row-key]").length ?? 0;
      await grid.addRow();
      await settle(this.registry.root);
      const after = grid.root()?.querySelectorAll("[data-row-key]").length ?? 0;
      return after > before
        ? { action_id: action.id, status: "applied", observed: { value: String(after) } }
        : fail("ROW_NOT_ADDED");
    }
    const control = this.registry.resolve(action.ref);
    if (!control) return fail("STALE_REF");
    const { el, adapter } = control;
    const described = adapter.describe(el, { root: this.registry.root });
    const enabled = described.enabled ?? !(el as HTMLInputElement).disabled;
    if (!enabled || (el as HTMLInputElement).readOnly || el.getAttribute("aria-readonly") === "true") {
      return fail("NOT_EDITABLE");
    }
    try {
      switch (action.op) {
        case "search": {
          if (!adapter.search) return fail("UNSUPPORTED");
          const options = await adapter.search(el, action.query, signal);
          return { action_id: action.id, status: "applied", options };
        }
        case "choose_result": {
          if (!adapter.choose) return fail("UNSUPPORTED");
          await adapter.choose(el, action.option_id);
          break;
        }
        case "select_option":
        case "select_many": {
          const wanted = action.op === "select_option" ? [action.option_id] : action.option_ids;
          const available = new Set((described.options ?? []).filter((o) => !o.disabled).map((o) => o.id));
          if (!wanted.every((id) => available.has(id))) return fail("OPTION_NOT_AVAILABLE");
          if (!adapter.set) return fail("UNSUPPORTED");
          await adapter.set(el, action.op === "select_option" ? action.option_id : action.option_ids);
          break;
        }
        case "set_value": {
          if (!adapter.set || !described.capabilities.includes("set")) return fail("UNSUPPORTED");
          await adapter.set(el, action.value);
          break;
        }
      }
    } catch (error) {
      return fail(error instanceof Error ? error.message.slice(0, 40) : "FAILED");
    }
    await adapter.awaitReady?.(el);
    await settle(this.registry.root);
    const observed = await adapter.read(el);
    const expected: FieldValue =
      action.op === "set_value" ? action.value : action.op === "select_many" ? action.option_ids : action.option_id;
    return same(observed.value, expected)
      ? { action_id: action.id, status: "applied", observed }
      : { action_id: action.id, status: "failed", code: "NOT_APPLIED", observed };
  }
}
