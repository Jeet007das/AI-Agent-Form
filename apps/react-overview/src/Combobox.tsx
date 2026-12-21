// The host app's remote autocomplete: a WAI-ARIA combobox (input + listbox) used by real users.
import { useId, useRef, useState } from "react";
import { lookup, type LookupItem } from "./api";

interface Props {
  id: string;
  kind: string;
  value: string;
  onChange: (id: string) => void;
  invalid?: boolean;
  describedBy?: string;
  required?: boolean;
  minChars?: number;
}

export function Combobox({ id, kind, value, onChange, invalid, describedBy, required, minChars = 2 }: Props) {
  const listId = useId();
  const [text, setText] = useState("");
  const [items, setItems] = useState<LookupItem[]>([]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [active, setActive] = useState(0);
  const controller = useRef<AbortController | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // A value cleared from outside (form reset) clears the text: adjust state while rendering, not in an effect.
  const [previousValue, setPreviousValue] = useState(value);
  if (value !== previousValue) {
    setPreviousValue(value);
    if (!value && !open) setText("");
  }

  const search = (query: string) => {
    if (timer.current) clearTimeout(timer.current);
    controller.current?.abort();
    if (query.trim().length < minChars) {
      setItems([]);
      setBusy(false);
      setOpen(query.length > 0);
      return;
    }
    setBusy(true);
    setOpen(true);
    timer.current = setTimeout(async () => {
      const ctrl = new AbortController();
      controller.current = ctrl;
      try {
        const found = await lookup(kind, { q: query.trim() }, ctrl.signal);
        if (ctrl.signal.aborted) return;
        setItems(found);
        setFailed(false);
        setActive(0);
      } catch {
        if (!ctrl.signal.aborted) {
          setItems([]);
          setFailed(true);
        }
      } finally {
        if (!ctrl.signal.aborted) setBusy(false);
      }
    }, 250);
  };

  const choose = (item: LookupItem) => {
    setText(item.label);
    setOpen(false);
    onChange(item.id);
  };

  return (
    <div className="combo">
      <input
        id={id}
        className="input"
        role="combobox"
        aria-controls={listId}
        aria-expanded={open}
        aria-autocomplete="list"
        aria-invalid={invalid || undefined}
        aria-describedby={describedBy}
        aria-required={required || undefined}
        data-value={value}
        data-lookup={kind}
        autoComplete="off"
        placeholder={`Type ${minChars}+ characters to search`}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          if (value) onChange("");
          search(e.target.value);
        }}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        onKeyDown={(e) => {
          if (!open) return;
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setActive((i) => Math.min(i + 1, items.length - 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((i) => Math.max(i - 1, 0));
          } else if (e.key === "Enter" && items[active]) {
            e.preventDefault();
            choose(items[active]);
          } else if (e.key === "Escape") setOpen(false);
        }}
      />
      <ul id={listId} role="listbox" className="combo-list" hidden={!open} aria-busy={busy || undefined}>
        {busy && <li className="combo-note">Searching…</li>}
        {!busy && failed && (
          <li className="combo-note" data-error>
            Search is unavailable. Try again.
          </li>
        )}
        {!busy && !failed && open && items.length === 0 && text.trim().length >= minChars && (
          <li className="combo-note" data-empty>
            No matches
          </li>
        )}
        {!busy &&
          items.map((item, index) => (
            <li
              key={item.id}
              role="option"
              data-value={item.id}
              aria-selected={index === active}
              className="combo-option"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => choose(item)}
            >
              <span data-option-label>{item.label}</span>
              {item.detail && (
                <span className="detail" data-option-detail>
                  {item.detail}
                </span>
              )}
            </li>
          ))}
      </ul>
    </div>
  );
}
