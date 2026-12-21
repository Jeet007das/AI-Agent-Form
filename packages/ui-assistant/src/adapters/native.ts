// Native HTML controls. Values go in through the element's own setter plus the input/change events every
// framework listens to (React, Angular value accessors, Vue v-model), so the host's state updates normally.
import { clean, fire, nativeValueSetter } from "../dom";
import type { ControlAdapter, FieldKind, FieldValue, OptionDesc } from "../types";

const TEXT_TYPES = new Set(["text", "search", "email", "tel", "url", "number", "date", ""]);
const MAX_OPTIONS = 50;

function kindOf(el: HTMLElement): FieldKind {
  if (el instanceof HTMLTextAreaElement) return "textarea";
  if (el instanceof HTMLSelectElement) return "select";
  const input = el as HTMLInputElement;
  if (input.type === "checkbox") return "checkbox";
  if (input.type === "number" || input.inputMode === "decimal" || input.inputMode === "numeric") return "number";
  if (input.type === "date") return "date";
  return "text";
}

export function selectOptions(el: HTMLSelectElement): { options: OptionDesc[]; truncated: boolean } {
  const all = Array.from(el.options).filter((o) => o.value !== "");
  return {
    options: all
      .slice(0, MAX_OPTIONS)
      .map((o) => ({ id: o.value, label: clean(o.text), ...(o.disabled ? { disabled: true } : {}) })),
    truncated: all.length > MAX_OPTIONS,
  };
}

export const nativeAdapter: ControlAdapter = {
  name: "native",

  supports(el) {
    if (el instanceof HTMLTextAreaElement || (el instanceof HTMLSelectElement && !el.multiple)) return true;
    return (
      el instanceof HTMLInputElement &&
      el.getAttribute("role") !== "combobox" &&
      (TEXT_TYPES.has(el.type) || el.type === "checkbox")
    );
  },

  describe(el) {
    const kind = kindOf(el);
    const input = el as HTMLInputElement;
    if (kind === "select") {
      const select = el as HTMLSelectElement;
      const { options, truncated } = selectOptions(select);
      const chosen = select.selectedOptions[0];
      return {
        kind,
        value: select.value || null,
        value_label: select.value ? clean(chosen?.text) : null,
        options,
        ...(truncated ? { options_truncated: true } : {}),
        capabilities: ["select"],
      };
    }
    if (kind === "checkbox") return { kind, value: input.checked, capabilities: ["set"] };
    const constraints: NonNullable<ReturnType<ControlAdapter["describe"]>["constraints"]> = {};
    if (input.min) constraints.min = input.min;
    if (input.max) constraints.max = input.max;
    if (input.step) constraints.step = input.step;
    if (input.maxLength > 0) constraints.max_length = input.maxLength;
    if (input.minLength > 0) constraints.min_length = input.minLength;
    return { kind, value: input.value === "" ? null : input.value, capabilities: ["set"], constraints };
  },

  async read(el) {
    if (el instanceof HTMLSelectElement) {
      return { value: el.value || null, value_label: el.value ? clean(el.selectedOptions[0]?.text) : null };
    }
    const input = el as HTMLInputElement;
    if (input.type === "checkbox") return { value: input.checked };
    return { value: input.value === "" ? null : input.value };
  },

  async set(el, value: FieldValue) {
    const input = el as HTMLInputElement;
    if (input.type === "checkbox") {
      if (input.checked !== (value === true)) input.click();
      return;
    }
    if (el instanceof HTMLSelectElement) {
      const option = Array.from(el.options).find((o) => o.value === value);
      if (!option || option.disabled) throw new Error("OPTION_NOT_AVAILABLE");
    }
    const text = typeof value === "string" ? value : "";
    nativeValueSetter(el as HTMLInputElement)(text);
    fire(el, "input", "change", "blur");
  },
};

/** Radio buttons grouped by a fieldset / role=radiogroup container. */
export const radioGroupAdapter: ControlAdapter = {
  name: "radio-group",

  supports(el) {
    return el.matches('fieldset, [role="radiogroup"]') && el.querySelector('input[type="radio"]') !== null;
  },

  claims(el) {
    return Array.from(el.querySelectorAll<HTMLElement>('input[type="radio"]'));
  },

  describe(el) {
    const radios = Array.from(el.querySelectorAll<HTMLInputElement>('input[type="radio"]'));
    const checked = radios.find((r) => r.checked);
    const labelOf = (r: HTMLInputElement) =>
      clean(
        Array.from(r.labels ?? [])
          .map((l) => l.textContent)
          .join(" "),
      ) || r.value;
    return {
      kind: "radio",
      value: checked?.value ?? null,
      value_label: checked ? labelOf(checked) : null,
      options: radios.map((r) => ({ id: r.value, label: labelOf(r), ...(r.disabled ? { disabled: true } : {}) })),
      capabilities: ["select"],
      required: radios.some((r) => r.required) || el.getAttribute("aria-required") === "true" ? true : null,
      enabled: radios.some((r) => !r.disabled),
    };
  },

  async read(el) {
    const checked = el.querySelector<HTMLInputElement>('input[type="radio"]:checked');
    return { value: checked?.value ?? null };
  },

  async set(el, value) {
    const radio = Array.from(el.querySelectorAll<HTMLInputElement>('input[type="radio"]')).find(
      (r) => r.value === value,
    );
    if (!radio || radio.disabled) throw new Error("OPTION_NOT_AVAILABLE");
    if (!radio.checked) radio.click();
  },
};

/** A set of checkboxes in a fieldset / role=group: a multi-select. */
export const checkboxGroupAdapter: ControlAdapter = {
  name: "checkbox-group",

  supports(el) {
    return el.matches('fieldset, [role="group"]') && el.querySelectorAll('input[type="checkbox"]').length >= 2;
  },

  claims(el) {
    return Array.from(el.querySelectorAll<HTMLElement>('input[type="checkbox"], input[data-assistant-ignore]'));
  },

  describe(el) {
    const boxes = Array.from(el.querySelectorAll<HTMLInputElement>('input[type="checkbox"]'));
    const labelOf = (b: HTMLInputElement) =>
      clean(
        Array.from(b.labels ?? [])
          .map((l) => l.textContent)
          .join(" "),
      ) || b.value;
    const selected = boxes.filter((b) => b.checked);
    return {
      kind: "multiselect",
      value: selected.map((b) => b.value),
      value_label: selected.map(labelOf).join(", ") || null,
      options: boxes
        .slice(0, MAX_OPTIONS)
        .map((b) => ({ id: b.value, label: labelOf(b), ...(b.disabled ? { disabled: true } : {}) })),
      capabilities: ["select"],
      required: el.getAttribute("aria-required") === "true" ? true : null,
      enabled: boxes.some((b) => !b.disabled),
    };
  },

  async read(el) {
    return {
      value: Array.from(el.querySelectorAll<HTMLInputElement>('input[type="checkbox"]:checked')).map((b) => b.value),
    };
  },

  async set(el, value) {
    const wanted = new Set(Array.isArray(value) ? value : []);
    const boxes = Array.from(el.querySelectorAll<HTMLInputElement>('input[type="checkbox"]'));
    for (const id of wanted) {
      if (!boxes.some((b) => b.value === id && !b.disabled)) throw new Error("OPTION_NOT_AVAILABLE");
    }
    for (const box of boxes) {
      if (box.checked !== wanted.has(box.value)) box.click();
    }
  },
};
