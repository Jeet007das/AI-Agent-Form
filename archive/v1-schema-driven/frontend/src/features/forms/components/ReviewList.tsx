import { useEffect, useState } from "react";
import type {
  ColumnDefinition,
  FieldDefinition,
  FormSchema,
  FormValues,
  TableRow,
} from "../../../shared/api/types";
import { assistantApi } from "../../assistant/api/assistantApi";
import { isEmpty, isVisible } from "../validation/conditions";

function optionLabel(def: FieldDefinition | ColumnDefinition, value: unknown): string {
  return def.options?.find((o) => o.value === value)?.label ?? String(value);
}

function OptionLabel({ formId, fieldId, value }: { formId: string; fieldId: string; value: string }) {
  const [label, setLabel] = useState(value);
  useEffect(() => {
    const controller = new AbortController();
    assistantApi
      .searchOptions(formId, fieldId, { value }, controller.signal)
      .then((found) => setLabel(found[0]?.label ?? value))
      .catch(() => undefined);
    return () => controller.abort();
  }, [formId, fieldId, value]);
  return <>{label}</>;
}

function FieldValue({
  schema,
  field,
  value,
}: {
  schema: FormSchema;
  field: FieldDefinition;
  value: unknown;
}) {
  switch (field.type) {
    case "checkbox":
      return <>{value ? "Yes" : "No"}</>;
    case "select":
      return <>{optionLabel(field, value)}</>;
    case "multi_select":
      return <>{(value as string[]).map((v) => optionLabel(field, v)).join(", ")}</>;
    case "autocomplete":
      return <OptionLabel formId={schema.form_id} fieldId={field.field_id} value={String(value)} />;
    case "table":
      return (
        <ul className="review-list__rows">
          {(value as TableRow[]).map((row) => (
            <li key={row.row_id}>
              {(field.columns ?? [])
                .filter((c) => !isEmpty(row[c.column_id]))
                .map((c, i) => {
                  const shown =
                    c.type === "select" ? optionLabel(c, row[c.column_id]) : String(row[c.column_id]);
                  return i === 0 ? shown : `${c.label}: ${shown}`;
                })
                .join(" · ")}
            </li>
          ))}
        </ul>
      );
    default:
      return <>{String(value)}</>;
  }
}

/** What will be submitted: visible, non-empty fields only (hidden conditional fields are dropped). */
export function ReviewList({ schema, values }: { schema: FormSchema; values: FormValues }) {
  return (
    <dl className="review-list">
      {schema.fields
        .filter((f) => isVisible(f, values) && (!isEmpty(values[f.field_id]) || f.type === "checkbox"))
        .map((f) => (
          <div key={f.field_id} className="review-list__row">
            <dt>{f.label}</dt>
            <dd>
              <FieldValue schema={schema} field={f} value={values[f.field_id]} />
            </dd>
          </div>
        ))}
    </dl>
  );
}
