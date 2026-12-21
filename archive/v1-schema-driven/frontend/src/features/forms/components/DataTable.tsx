import type { ColumnDefinition, FieldDefinition, TableRow } from "../../../shared/api/types";
import { newRowId } from "../../../shared/lib/ids";

interface Props {
  field: FieldDefinition;
  rows: TableRow[];
  rowErrors: Record<string, Record<string, string[]>>;
  disabled: boolean;
  onAdd: (row: TableRow) => void;
  onUpdate: (rowId: string, columnId: string, value: unknown) => void;
  onDelete: (rowId: string) => void;
}

function Cell({
  column,
  row,
  disabled,
  errors,
  onChange,
}: {
  column: ColumnDefinition;
  row: TableRow;
  disabled: boolean;
  errors?: string[];
  onChange: (value: unknown) => void;
}) {
  const value = row[column.column_id];
  const label = `${column.label}, row ${String(row.activity_name ?? row.row_id)}`;
  const invalid = Boolean(errors?.length);
  if (column.type === "select") {
    return (
      <select
        className="input input--cell"
        aria-label={label}
        aria-invalid={invalid}
        disabled={disabled}
        value={typeof value === "string" ? value : ""}
        onChange={(e) => onChange(e.target.value || null)}
      >
        <option value="">—</option>
        {(column.options ?? []).map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    );
  }
  return (
    <input
      className="input input--cell"
      aria-label={label}
      aria-invalid={invalid}
      title={errors?.join(" ")}
      disabled={disabled}
      type={column.type === "number" ? "number" : column.type === "date" ? "date" : "text"}
      inputMode={column.type === "number" ? "numeric" : undefined}
      value={value === null || value === undefined ? "" : String(value)}
      onChange={(e) => {
        const raw = e.target.value;
        if (column.type === "number") onChange(raw === "" ? null : Number(raw));
        else onChange(raw === "" ? null : raw);
      }}
    />
  );
}

export function DataTable({ field, rows, rowErrors, disabled, onAdd, onUpdate, onDelete }: Props) {
  const columns = field.columns ?? [];
  const addRow = () => {
    const row: TableRow = { row_id: newRowId() };
    for (const column of columns) {
      if (column.default !== undefined && column.default !== null) row[column.column_id] = column.default;
    }
    onAdd(row);
  };

  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.column_id} scope="col">
                {c.label}
                {c.required && (
                  <span className="req" aria-hidden="true">
                    {" "}
                    *
                  </span>
                )}
              </th>
            ))}
            <th scope="col">
              <span className="visually-hidden">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr>
              <td colSpan={columns.length + 1} className="data-table__empty">
                No activities yet.
              </td>
            </tr>
          )}
          {rows.map((row) => (
            <tr key={row.row_id}>
              {columns.map((column) => {
                const errors = rowErrors[row.row_id]?.[column.column_id];
                return (
                  <td key={column.column_id} className={errors ? "has-error" : undefined}>
                    <Cell
                      column={column}
                      row={row}
                      disabled={disabled}
                      errors={errors}
                      onChange={(value) => onUpdate(row.row_id, column.column_id, value)}
                    />
                    {errors && <span className="cell-error">{errors[0]}</span>}
                  </td>
                );
              })}
              <td className="data-table__actions">
                <button
                  type="button"
                  className="icon-button"
                  disabled={disabled}
                  aria-label={`Remove ${String(row.activity_name ?? "row")}`}
                  onClick={() => onDelete(row.row_id)}
                >
                  ×
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" className="btn btn--small btn--ghost" onClick={addRow} disabled={disabled}>
        + Add activity
      </button>
    </div>
  );
}
