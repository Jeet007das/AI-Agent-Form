import type { FormPatch, PatchChange } from "../../../shared/api/types";

function ChangeLine({ change }: { change: PatchChange }) {
  const verb =
    change.op === "add_row"
      ? "Add"
      : change.op === "delete_row"
        ? "Remove"
        : change.op === "clear_field"
          ? "Clear"
          : "Set";
  return (
    <li className={`change${change.destructive ? " change--destructive" : ""}`}>
      <span className="change__label">
        {verb} {change.label}
      </span>
      {change.overwrite || change.destructive ? (
        <span className="change__diff">
          <del>{change.before_display}</del>
          <span aria-hidden="true"> → </span>
          <ins>{change.after_display}</ins>
        </span>
      ) : (
        <span className="change__diff">
          <ins>{change.after_display}</ins>
        </span>
      )}
    </li>
  );
}

interface PendingProps {
  patch: FormPatch;
  busy: boolean;
  onApply: () => void;
  onReject: () => void;
}

/** A proposed update that changes or removes existing values. Nothing happens until the user decides. */
export function PendingPatchCard({ patch, busy, onApply, onReject }: PendingProps) {
  return (
    <section className="card card--patch" aria-label="Proposed changes">
      <header className="card__header">
        <span className="tag tag--warn">Check before applying</span>
      </header>
      <p className="card__text">This update replaces or removes values you already have:</p>
      <ul className="changes">
        {(patch.summary ?? []).map((change, index) => (
          <ChangeLine key={`${change.field_id}-${change.row_id ?? ""}-${index}`} change={change} />
        ))}
      </ul>
      <div className="card__actions">
        <button type="button" className="btn btn--ghost" onClick={onReject} disabled={busy}>
          Keep current values
        </button>
        <button type="button" className="btn btn--primary" onClick={onApply} disabled={busy}>
          Apply changes
        </button>
      </div>
    </section>
  );
}

interface AppliedProps {
  patch: FormPatch;
  undone: boolean;
  onUndo: () => void;
}

export function AppliedPatchNote({ patch, undone, onUndo }: AppliedProps) {
  const count = patch.operations.length;
  return (
    <div className="applied-note" role="status">
      <span>
        {undone
          ? "Undid the last update."
          : `Applied ${count} ${count === 1 ? "change" : "changes"} to the form.`}
      </span>
      {!undone && (
        <button type="button" className="link-button" onClick={onUndo}>
          Undo
        </button>
      )}
    </div>
  );
}
