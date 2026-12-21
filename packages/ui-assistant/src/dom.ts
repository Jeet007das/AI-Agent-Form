// DOM helpers: semantic labels, visibility, eligibility. Everything here reads the rendered page only.

const SENSITIVE =
  /\b(password|passcode|otp|one[- ]time|pin|cvv|cvc|card number|iban|account (number|no)|ifsc|bank|signature)\b/i;
const EXCLUDED_TYPES = new Set(["hidden", "password", "file", "submit", "button", "reset", "image"]);
const EXCLUDED_AUTOCOMPLETE = new Set(["one-time-code", "cc-number", "cc-csc", "current-password", "new-password"]);

export function clean(text: string | null | undefined, max = 120): string {
  return (text ?? "")
    .replace(/\s+/g, " ")
    .replace(/\s*\*\s*$/, "")
    .replace(/\s*\(required\)\s*$/i, "")
    .trim()
    .slice(0, max);
}

function textOfIds(root: Document | ShadowRoot, ids: string | null): string {
  if (!ids) return "";
  return ids
    .split(/\s+/)
    .map((id) => root.getElementById?.(id)?.textContent ?? "")
    .join(" ");
}

function ownText(el: Element): string {
  // Label text without the text of nested form controls (for wrapping labels).
  let text = "";
  el.childNodes.forEach((node) => {
    if (node.nodeType === Node.TEXT_NODE) text += node.textContent ?? "";
    else if (node instanceof HTMLElement && !node.matches("input,select,textarea,[role=combobox]")) {
      text += " " + ownText(node);
    }
  });
  return text;
}

export interface LabelInfo {
  label: string;
  confidence: "high" | "low";
}

export function columnHeader(el: HTMLElement): string {
  const cell = el.closest("td, th");
  const table = cell?.closest("table");
  if (!cell || !table) return "";
  const headerIds = cell.getAttribute("headers");
  if (headerIds) return textOfIds(el.ownerDocument, headerIds);
  const index = (cell as HTMLTableCellElement).cellIndex;
  const header = table.tHead?.rows[0]?.cells[index];
  return header?.textContent ?? "";
}

export function labelOf(el: HTMLElement): LabelInfo {
  const doc = el.ownerDocument;
  const candidates = [
    textOfIds(doc, el.getAttribute("aria-labelledby")),
    el.getAttribute("aria-label"),
    ...Array.from((el as HTMLInputElement).labels ?? []).map((l) => ownText(l)),
    el.matches("fieldset") ? (el.querySelector(":scope > legend")?.textContent ?? "") : "",
    columnHeader(el),
  ];
  for (const candidate of candidates) {
    const label = clean(candidate);
    if (label) return { label, confidence: "high" };
  }
  const fallback = clean(el.getAttribute("placeholder") ?? el.getAttribute("title"));
  return { label: fallback, confidence: "low" };
}

export function describedBy(el: HTMLElement): string | undefined {
  const text = clean(textOfIds(el.ownerDocument, el.getAttribute("aria-describedby")), 160);
  return text || undefined;
}

export function sectionOf(el: HTMLElement, root: HTMLElement): string | undefined {
  let node: HTMLElement | null = el.parentElement;
  while (node && node !== root && root.contains(node)) {
    if (node.matches("fieldset") && node !== el) {
      const legend = clean(node.querySelector(":scope > legend")?.textContent);
      if (legend) return legend;
    }
    if (node.matches("section, [role=region], [role=group][aria-labelledby]")) {
      const heading = clean(
        textOfIds(node.ownerDocument, node.getAttribute("aria-labelledby")) ||
          node.getAttribute("aria-label") ||
          node.querySelector(":scope > h2, :scope > h3, :scope > header h2, :scope > header h3")?.textContent,
      );
      if (heading) return heading;
    }
    node = node.parentElement;
  }
  return undefined;
}

export function isVisible(el: HTMLElement, root: HTMLElement): boolean {
  if (!el.isConnected || !root.contains(el)) return false;
  let node: HTMLElement | null = el;
  while (node) {
    if (node.hidden || node.getAttribute("aria-hidden") === "true" || node.hasAttribute("inert")) return false;
    const style = node.ownerDocument.defaultView?.getComputedStyle(node);
    if (style && (style.display === "none" || style.visibility === "hidden")) return false;
    if (node === root) break;
    node = node.parentElement;
  }
  return true;
}

export function isManualOnly(el: HTMLElement): boolean {
  return Boolean(el.closest('[data-assistant="manual-only"]'));
}

export function isIgnored(el: HTMLElement): boolean {
  return Boolean(el.closest("[data-assistant-ignore], form-assistant"));
}

/** Controls that must never appear in a snapshot, whatever their label says. */
export function isSensitive(el: HTMLElement, label: string): boolean {
  if (el instanceof HTMLInputElement) {
    if (EXCLUDED_TYPES.has(el.type)) return true;
    if (EXCLUDED_AUTOCOMPLETE.has((el.getAttribute("autocomplete") ?? "").toLowerCase())) return true;
  }
  return SENSITIVE.test(label) || SENSITIVE.test(el.getAttribute("name") ?? "");
}

export function requiredOf(el: HTMLElement): boolean | null {
  const aria = el.getAttribute("aria-required");
  if (aria === "true" || (el as HTMLInputElement).required) return true;
  if (aria === "false") return false;
  return null; // unknown: the host may still require it on submit
}

export function rowOf(el: HTMLElement): { grid: string; key: string; index: number } | undefined {
  const row = el.closest<HTMLElement>("[data-row-key]");
  if (!row) return undefined;
  const table = row.closest("table, [role=grid], [data-assistant-grid]");
  const grid = clean(
    table?.getAttribute("aria-label") ||
      textOfIds(el.ownerDocument, table?.getAttribute("aria-labelledby") ?? null) ||
      table?.querySelector("caption")?.textContent,
  );
  const siblings = row.parentElement
    ? Array.from(row.parentElement.querySelectorAll(":scope > [data-row-key]"))
    : [row];
  return { grid, key: row.dataset.rowKey ?? "", index: siblings.indexOf(row) + 1 };
}

export const nativeValueSetter = (el: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement) => {
  const proto =
    el instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype
      : el instanceof HTMLSelectElement
        ? HTMLSelectElement.prototype
        : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
  if (!setter) throw new Error("UNSUPPORTED_CONTROL");
  return (value: string) => setter.call(el, value);
};

export function fire(el: HTMLElement, ...types: string[]): void {
  for (const type of types) {
    el.dispatchEvent(type === "blur" ? new FocusEvent("blur") : new Event(type, { bubbles: true }));
  }
}

export const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
