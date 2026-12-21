// Discovery and the element registry. Refs are opaque tokens that live only in this browser; the service
// never sees selectors or HTML. The revision changes whenever the form changes, so stale plans are caught.
import { checkboxGroupAdapter, nativeAdapter, radioGroupAdapter } from "./adapters/native";
import { comboboxAdapter } from "./adapters/combobox";
import {
  clean,
  describedBy,
  isIgnored,
  isManualOnly,
  isSensitive,
  isVisible,
  labelOf,
  requiredOf,
  rowOf,
  sectionOf,
} from "./dom";
import type { Control, ControlAdapter, FieldDescriptor, GridRegistration, Snapshot } from "./types";

const CANDIDATES = 'fieldset, [role="radiogroup"], [role="group"], input, select, textarea';
const MAX_FIELDS = 150;

export const defaultAdapters: ControlAdapter[] = [
  comboboxAdapter,
  radioGroupAdapter,
  checkboxGroupAdapter,
  nativeAdapter,
];

export class Registry {
  private readonly refs = new WeakMap<HTMLElement, string>();
  private readonly byRef = new Map<string, Control>();
  private readonly gridRefs = new Map<string, GridRegistration>();
  private counter = 0;
  private revisionNumber = 0;
  private readonly observer: MutationObserver;
  private readonly onEvent = () => this.bump();
  readonly instance = Math.random().toString(36).slice(2, 8);

  constructor(
    readonly root: HTMLElement,
    private readonly adapters: ControlAdapter[] = defaultAdapters,
    private readonly grids: GridRegistration[] = [],
  ) {
    this.observer = new MutationObserver(() => this.bump());
    this.observer.observe(root, { subtree: true, childList: true, attributes: true, characterData: true });
    root.addEventListener("input", this.onEvent, true);
    root.addEventListener("change", this.onEvent, true);
  }

  get revision(): string {
    return `${this.instance}:${this.revisionNumber}`;
  }

  bump(): void {
    this.revisionNumber += 1;
  }

  /** Records pending mutations now, so a snapshot's revision reflects everything already rendered. */
  flush(): void {
    if (this.observer.takeRecords().length) this.bump();
  }

  destroy(): void {
    this.observer.disconnect();
    this.root.removeEventListener("input", this.onEvent, true);
    this.root.removeEventListener("change", this.onEvent, true);
    this.byRef.clear();
  }

  private refFor(el: HTMLElement): string {
    let ref = this.refs.get(el);
    if (!ref) {
      this.counter += 1;
      ref = `f${this.counter}`;
      this.refs.set(el, ref);
    }
    return ref;
  }

  /** Finds the logical controls currently rendered inside the root. */
  controls(): { controls: Control[]; manualOnly: string[] } {
    const claimed = new Set<HTMLElement>();
    const controls: Control[] = [];
    const manualOnly: string[] = [];
    for (const el of Array.from(this.root.querySelectorAll<HTMLElement>(CANDIDATES))) {
      if (claimed.has(el) || isIgnored(el)) continue;
      const adapter = this.adapters.find((a) => a.supports(el));
      if (!adapter) continue;
      adapter.claims?.(el).forEach((child) => claimed.add(child));
      if (!isVisible(el, this.root)) continue;
      if (isManualOnly(el)) {
        const label = labelOf(el).label;
        if (label && !manualOnly.includes(label)) manualOnly.push(label);
        continue;
      }
      controls.push({ el, adapter });
    }
    return { controls, manualOnly };
  }

  snapshot(): Snapshot {
    this.flush();
    const { controls, manualOnly } = this.controls();
    const fields: FieldDescriptor[] = [];
    this.byRef.clear();
    for (const control of controls) {
      if (fields.length >= MAX_FIELDS) break;
      const { el, adapter } = control;
      const { label, confidence } = labelOf(el);
      if (!label || isSensitive(el, label)) continue;
      const described = adapter.describe(el, { root: this.root });
      const input = el as HTMLInputElement;
      const ref = this.refFor(el);
      this.byRef.set(ref, control);
      const row = rowOf(el);
      const section = sectionOf(el, this.root);
      const description = describedBy(el);
      fields.push({
        ...described,
        ref,
        label,
        confidence,
        ...(section ? { section } : {}),
        ...(row ? { row } : {}),
        ...(description ? { description } : {}),
        required: described.required !== undefined ? described.required : requiredOf(el),
        enabled: described.enabled !== undefined ? described.enabled : !input.disabled,
        read_only: described.read_only ?? (input.readOnly === true || el.getAttribute("aria-readonly") === "true"),
        invalid: el.getAttribute("aria-invalid") === "true",
      });
    }
    this.gridRefs.clear();
    const grids = this.grids
      .map((grid, index) => {
        const gridRoot = grid.root();
        if (!gridRoot || !isVisible(gridRoot, this.root)) return null;
        const ref = `g${index + 1}`;
        this.gridRefs.set(ref, grid);
        const headers = gridRoot.closest("table")?.tHead?.rows[0]?.cells ?? [];
        const columns = Array.from(headers)
          .map((th) => clean(th.textContent))
          .filter(Boolean)
          .slice(0, 20);
        return {
          ref,
          label: clean(grid.label),
          columns,
          row_count: gridRoot.querySelectorAll("[data-row-key]").length,
          can_add_row: true,
        };
      })
      .filter((g): g is NonNullable<typeof g> => g !== null);
    const formLabel = clean(
      this.root.getAttribute("aria-label") ||
        this.root.ownerDocument.getElementById(this.root.getAttribute("aria-labelledby") ?? "")?.textContent ||
        this.root.querySelector("h1, h2")?.textContent,
    );
    return {
      revision: this.revision,
      form_label: formLabel,
      fields,
      grids,
      manual_only: manualOnly.slice(0, 20),
      busy: this.root.querySelector('[aria-busy="true"]') !== null,
    };
  }

  /** The control behind a ref, only if it is still connected, visible, inside the root and allowed. */
  resolve(ref: string): Control | null {
    const control = this.byRef.get(ref);
    if (!control) return null;
    const { el } = control;
    if (!el.isConnected || !isVisible(el, this.root) || isManualOnly(el) || isIgnored(el)) return null;
    return control;
  }

  grid(ref: string): GridRegistration | null {
    return this.gridRefs.get(ref) ?? null;
  }
}
