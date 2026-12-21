import { useEffect, useSyncExternalStore } from "react";
import type { SubmissionResult } from "../../../shared/api/types";
import type { FormStore } from "../state/FormStore";
import { isRequired, isVisible } from "../validation/conditions";
import { FormField } from "./FormField";

interface Props {
  store: FormStore;
  showAllErrors: boolean;
  submission: SubmissionResult | null;
  onEdited: () => void;
  onReview: () => void;
}

const HIGHLIGHT_MS = 6000;

export function DemoForm({ store, showAllErrors, submission, onEdited, onReview }: Props) {
  const state = useSyncExternalStore(store.subscribe, store.getState);
  const { schema } = store;
  const disabled = state.readOnly || state.submitting;

  // Fade assistant highlights after a few seconds.
  useEffect(() => {
    const ids = Object.keys(state.highlighted);
    if (!ids.length) return;
    const timer = setTimeout(() => store.dispatch({ type: "clearHighlight", fieldIds: ids }), HIGHLIGHT_MS);
    return () => clearTimeout(timer);
  }, [state.highlighted, store]);

  const edit = (action: Parameters<FormStore["dispatch"]>[0]) => {
    store.dispatch(action);
    onEdited();
  };

  const missing = new Set(state.validation.missingRequired);
  const problemCount =
    state.validation.missingRequired.length +
    Object.keys(state.fieldErrors).length +
    Object.keys(state.validation.rowErrors).length;

  return (
    <section className="panel panel--form" aria-label={schema.title}>
      <div className="panel__scroll">
        <header className="form-head">
          <h1 className="form-head__title">{schema.title}</h1>
          {schema.description && <p className="form-head__desc">{schema.description}</p>}
        </header>

        {submission && (
          <div className="submitted-banner" role="status">
            <strong>Submitted</strong>
            <span>
              Reference <code>{submission.reference}</code>
            </span>
          </div>
        )}

        <form className="form-grid" onSubmit={(e) => e.preventDefault()} noValidate>
          {schema.fields
            .filter((field) => isVisible(field, state.values))
            .map((field) => {
              const errors = [...(state.fieldErrors[field.field_id] ?? [])];
              if (showAllErrors && missing.has(field.field_id)) errors.unshift("Required.");
              return (
                <FormField
                  key={field.field_id}
                  formId={schema.form_id}
                  field={field}
                  value={state.values[field.field_id]}
                  required={isRequired(field, state.values)}
                  errors={errors}
                  rowErrors={state.validation.rowErrors[field.field_id] ?? {}}
                  highlighted={field.field_id in state.highlighted}
                  disabled={disabled}
                  onChange={(value) => edit({ type: "edit", fieldId: field.field_id, value })}
                  onAddRow={(row) => edit({ type: "addRow", fieldId: field.field_id, row })}
                  onUpdateCell={(rowId, columnId, value) =>
                    edit({ type: "updateCell", fieldId: field.field_id, rowId, columnId, value })
                  }
                  onDeleteRow={(rowId) => edit({ type: "deleteRow", fieldId: field.field_id, rowId })}
                />
              );
            })}
        </form>
      </div>

      {!submission && (
        <footer className="panel__footer form-foot">
          <span className={`form-foot__status${problemCount ? "" : " is-ok"}`}>
            {problemCount
              ? `${problemCount} ${problemCount === 1 ? "thing" : "things"} left to fill in or fix`
              : "Ready to review"}
            {state.dirtyFieldIds.length > 0 && <span className="saving"> · saving…</span>}
          </span>
          <button type="button" className="btn btn--primary" onClick={onReview} disabled={disabled}>
            Review &amp; submit
          </button>
        </footer>
      )}
    </section>
  );
}
