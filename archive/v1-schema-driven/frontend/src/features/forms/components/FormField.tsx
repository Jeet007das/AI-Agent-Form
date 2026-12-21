import type { FieldDefinition, TableRow } from "../../../shared/api/types";
import { AutocompleteField } from "./AutocompleteField";
import { DataTable } from "./DataTable";

interface Props {
  formId: string;
  field: FieldDefinition;
  value: unknown;
  required: boolean;
  errors: string[];
  rowErrors: Record<string, Record<string, string[]>>;
  highlighted: boolean;
  disabled: boolean;
  onChange: (value: unknown) => void;
  onAddRow: (row: TableRow) => void;
  onUpdateCell: (rowId: string, columnId: string, value: unknown) => void;
  onDeleteRow: (rowId: string) => void;
}

export function FormField(props: Props) {
  const { formId, field, value, required, errors, highlighted, disabled, onChange } = props;
  const inputId = `field-${field.field_id}`;
  const helpId = field.help ? `${inputId}-help` : undefined;
  const errorId = errors.length ? `${inputId}-error` : undefined;
  const describedBy = [helpId, errorId].filter(Boolean).join(" ") || undefined;
  const invalid = errors.length > 0;
  const text = typeof value === "string" ? value : "";

  let control;
  switch (field.type) {
    case "textarea":
      control = (
        <textarea
          id={inputId}
          className="input input--area"
          rows={3}
          value={text}
          disabled={disabled}
          aria-invalid={invalid}
          aria-describedby={describedBy}
          onChange={(e) => onChange(e.target.value || null)}
        />
      );
      break;
    case "number":
      control = (
        <input
          id={inputId}
          className="input input--number"
          type="number"
          inputMode="numeric"
          value={typeof value === "number" ? value : ""}
          disabled={disabled}
          aria-invalid={invalid}
          aria-describedby={describedBy}
          onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
        />
      );
      break;
    case "date":
      control = (
        <input
          id={inputId}
          className="input input--date"
          type="date"
          value={text}
          disabled={disabled}
          aria-invalid={invalid}
          aria-describedby={describedBy}
          onChange={(e) => onChange(e.target.value || null)}
        />
      );
      break;
    case "select":
      control = (
        <select
          id={inputId}
          className="input"
          value={text}
          disabled={disabled}
          aria-invalid={invalid}
          aria-describedby={describedBy}
          onChange={(e) => onChange(e.target.value || null)}
        >
          <option value="">Choose…</option>
          {(field.options ?? []).map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      );
      break;
    case "multi_select": {
      const selected = Array.isArray(value) ? (value as string[]) : [];
      control = (
        <div
          className="checks"
          role="group"
          aria-labelledby={`${inputId}-label`}
          aria-describedby={describedBy}
        >
          {(field.options ?? []).map((o) => (
            <label key={o.value} className={`check-chip${selected.includes(o.value) ? " is-on" : ""}`}>
              <input
                type="checkbox"
                checked={selected.includes(o.value)}
                disabled={disabled}
                onChange={(e) =>
                  onChange(e.target.checked ? [...selected, o.value] : selected.filter((v) => v !== o.value))
                }
              />
              {o.label}
            </label>
          ))}
        </div>
      );
      break;
    }
    case "checkbox":
      control = (
        <label className="toggle">
          <input
            id={inputId}
            type="checkbox"
            checked={value === true}
            disabled={disabled}
            aria-describedby={describedBy}
            onChange={(e) => onChange(e.target.checked)}
          />
          <span>{value === true ? "Yes" : "No"}</span>
        </label>
      );
      break;
    case "autocomplete":
      control = (
        <AutocompleteField
          formId={formId}
          fieldId={field.field_id}
          inputId={inputId}
          value={typeof value === "string" ? value : null}
          disabled={disabled}
          invalid={invalid}
          describedBy={describedBy}
          onChange={onChange}
        />
      );
      break;
    case "table":
      control = (
        <DataTable
          field={field}
          rows={Array.isArray(value) ? (value as TableRow[]) : []}
          rowErrors={props.rowErrors}
          disabled={disabled}
          onAdd={props.onAddRow}
          onUpdate={props.onUpdateCell}
          onDelete={props.onDeleteRow}
        />
      );
      break;
    default:
      control = (
        <input
          id={inputId}
          className="input"
          type="text"
          value={text}
          disabled={disabled}
          aria-invalid={invalid}
          aria-describedby={describedBy}
          onChange={(e) => onChange(e.target.value || null)}
        />
      );
  }

  const labelTarget = field.type === "multi_select" || field.type === "table" ? undefined : inputId;
  return (
    <div
      className={`field field--${field.type}${highlighted ? " is-changed" : ""}${invalid ? " is-invalid" : ""}`}
      data-field-id={field.field_id}
    >
      <div className="field__head">
        {labelTarget ? (
          <label id={`${inputId}-label`} htmlFor={labelTarget} className="field__label">
            {field.label}
            {required && <span className="req"> *</span>}
          </label>
        ) : (
          <span id={`${inputId}-label`} className="field__label">
            {field.label}
            {required && <span className="req"> *</span>}
          </span>
        )}
        {highlighted && <span className="changed-badge">Filled by assistant</span>}
      </div>
      {control}
      {field.help && (
        <p id={helpId} className="field__help">
          {field.help}
        </p>
      )}
      {invalid && (
        <p id={errorId} className="field__error">
          {errors.join(" ")}
        </p>
      )}
    </div>
  );
}
