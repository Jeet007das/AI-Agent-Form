import { useEffect, useId, useState } from "react";
import type { Option } from "../../../shared/api/types";
import { assistantApi } from "../../assistant/api/assistantApi";

interface Props {
  formId: string;
  fieldId: string;
  inputId: string;
  value: string | null;
  disabled: boolean;
  invalid: boolean;
  describedBy?: string;
  onChange: (value: string | null) => void;
}

/** Options come only from the trusted backend provider; free text is never stored as a value. */
export function AutocompleteField({
  formId,
  fieldId,
  inputId,
  value,
  disabled,
  invalid,
  describedBy,
  onChange,
}: Props) {
  const listId = useId();
  const [query, setQuery] = useState("");
  const [resolved, setResolved] = useState<Option | null>(null);
  const [options, setOptions] = useState<Option[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [editing, setEditing] = useState(false);

  // Look up the label for the stored id (for example after the assistant picked an owner).
  useEffect(() => {
    if (!value) return;
    const controller = new AbortController();
    assistantApi
      .searchOptions(formId, fieldId, { value }, controller.signal)
      .then((found) => setResolved(found[0] ?? { value, label: value }))
      .catch(() => undefined);
    return () => controller.abort();
  }, [formId, fieldId, value]);
  const label = !value ? "" : resolved?.value === value ? resolved.label : value;

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      assistantApi
        .searchOptions(formId, fieldId, { q: query }, controller.signal)
        .then((found) => {
          setOptions(found);
          setActive(0);
        })
        .catch(() => setOptions([]));
    }, 200);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [formId, fieldId, query, open]);

  const choose = (option: Option) => {
    setEditing(false);
    setOpen(false);
    setQuery("");
    setResolved(option);
    onChange(option.value);
  };

  const shown = editing ? query : label;
  return (
    <div className="combobox">
      <input
        id={inputId}
        className="input"
        role="combobox"
        aria-expanded={open}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-invalid={invalid}
        aria-describedby={describedBy}
        autoComplete="off"
        disabled={disabled}
        value={shown}
        placeholder="Search people"
        onFocus={() => setOpen(true)}
        onBlur={() =>
          setTimeout(() => {
            setEditing(false);
            setOpen(false);
            setQuery("");
          }, 120)
        }
        onChange={(e) => {
          setEditing(true);
          setQuery(e.target.value);
          setOpen(true);
          if (!e.target.value) onChange(null);
        }}
        onKeyDown={(e) => {
          if (!open || !options.length) return;
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setActive((i) => Math.min(i + 1, options.length - 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((i) => Math.max(i - 1, 0));
          } else if (e.key === "Enter") {
            e.preventDefault();
            const option = options[active];
            if (option) choose(option);
          } else if (e.key === "Escape") {
            setOpen(false);
          }
        }}
      />
      {open && options.length > 0 && (
        <ul id={listId} role="listbox" className="combobox__list">
          {options.map((option, index) => (
            <li
              key={option.value}
              role="option"
              aria-selected={index === active}
              className={`combobox__option${index === active ? " is-active" : ""}`}
              onMouseDown={(e) => {
                e.preventDefault();
                choose(option);
              }}
            >
              {option.label}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
