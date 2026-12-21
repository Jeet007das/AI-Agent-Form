// Reusable adapter for the WAI-ARIA async combobox widget family (remote autocomplete).
//
// Widget contract, met by the host's own combobox component:
//  - input[role=combobox] with aria-controls pointing at its listbox, aria-expanded
//  - the selected option id is exposed as data-value on the input (empty when nothing is chosen)
//  - while searching, the listbox has aria-busy="true"; results are [role=option] elements with data-value;
//    an element with [data-empty] means "no results"
//  - optional: data-lookup="<source>" (and data-lookup-parent="<id>") name the master-data source the widget
//    already searches, rendered by the reusable component itself; never configured per business field
// The assistant types a search term through the input like a user would, reads the real options the widget
// fetched from the host API, and selects one by id. It never writes a raw string as the selection.
import { clean, fire, nativeValueSetter, sleep } from "../dom";
import type { ControlAdapter, OptionDesc } from "../types";

const MAX_RESULTS = 10;
const lastQuery = new WeakMap<HTMLElement, string>();
const attr = (value: string) => value.replace(/["\\]/g, "\\$&");
const SOURCE = /^[a-z][a-z0-9_]{0,31}$/;
const PARENT = /^[A-Za-z0-9_.:-]{1,64}$/;

function lookupOf(input: HTMLElement): { source: string; parent?: string } | undefined {
  const source = input.dataset.lookup ?? "";
  if (!SOURCE.test(source)) return undefined;
  const parent = input.dataset.lookupParent ?? "";
  return PARENT.test(parent) ? { source, parent } : { source };
}

function listboxOf(el: HTMLElement): HTMLElement | null {
  const id = el.getAttribute("aria-controls");
  return id ? el.ownerDocument.getElementById(id) : null;
}

function optionsOf(listbox: HTMLElement): OptionDesc[] {
  return Array.from(listbox.querySelectorAll<HTMLElement>('[role="option"][data-value]'))
    .slice(0, MAX_RESULTS)
    .map((option) => {
      const label = clean(option.querySelector("[data-option-label]")?.textContent ?? option.textContent);
      const detail = clean(option.querySelector("[data-option-detail]")?.textContent);
      return { id: option.dataset.value ?? "", label, ...(detail ? { detail } : {}) };
    });
}

async function waitForResults(
  el: HTMLElement,
  query: string,
  signal?: AbortSignal,
  timeoutMs = 6000,
): Promise<OptionDesc[]> {
  const started = Date.now();
  // Give the widget its debounce window before treating an idle listbox as final.
  await sleep(50);
  while (Date.now() - started < timeoutMs) {
    if (signal?.aborted) throw new DOMException("aborted", "AbortError");
    if (lastQuery.get(el) !== query) throw new Error("SUPERSEDED");
    const listbox = listboxOf(el);
    if (listbox && listbox.getAttribute("aria-busy") !== "true" && el.getAttribute("aria-expanded") === "true") {
      const options = optionsOf(listbox);
      if (options.length || listbox.querySelector("[data-empty]")) return options;
      if (listbox.querySelector("[data-error]")) throw new Error("LOOKUP_FAILED");
    }
    await sleep(40);
  }
  throw new Error("SEARCH_TIMEOUT");
}

export const comboboxAdapter: ControlAdapter = {
  name: "aria-combobox",

  supports(el) {
    return el.matches('input[role="combobox"][aria-controls]');
  },

  describe(el) {
    const input = el as HTMLInputElement;
    const id = input.dataset.value || null;
    return {
      kind: "combobox",
      value: id,
      value_label: id ? clean(input.value) : null,
      capabilities: ["search", "choose"],
      constraints: { min_query: Number(input.dataset.minQuery ?? 2) },
      ...(lookupOf(input) ? { lookup: lookupOf(input) } : {}),
    };
  },

  async read(el) {
    const input = el as HTMLInputElement;
    const id = input.dataset.value || null;
    return { value: id, value_label: id ? clean(input.value) : null };
  },

  async search(el, query, signal) {
    const input = el as HTMLInputElement;
    lastQuery.set(el, query);
    input.focus();
    nativeValueSetter(input)(query);
    fire(input, "input");
    try {
      return await waitForResults(el, query, signal);
    } catch (error) {
      // Hand the widget back closed: a host's own blur handling must not later close a list the person reopens.
      input.blur();
      throw error;
    }
  },

  async choose(el, optionId) {
    let listbox = listboxOf(el);
    let option = listbox?.querySelector<HTMLElement>(`[role="option"][data-value="${attr(optionId)}"]`);
    if (!option) {
      // The list closed since the search: search again with the same term, then pick from fresh results.
      const query = lastQuery.get(el);
      if (!query) throw new Error("OPTION_NOT_AVAILABLE");
      const results = await comboboxAdapter.search!(el, query);
      if (!results.some((r) => r.id === optionId)) throw new Error("OPTION_NOT_AVAILABLE");
      listbox = listboxOf(el);
      option = listbox?.querySelector<HTMLElement>(`[role="option"][data-value="${attr(optionId)}"]`);
      if (!option) throw new Error("OPTION_NOT_AVAILABLE");
    }
    option.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
    option.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    const started = Date.now();
    while ((el as HTMLInputElement).dataset.value !== optionId && Date.now() - started < 3000) await sleep(30);
    (el as HTMLInputElement).blur();
  },
};
