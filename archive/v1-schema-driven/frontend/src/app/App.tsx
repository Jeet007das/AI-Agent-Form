import { useRef, useState, useSyncExternalStore } from "react";
import { AssistantPanel } from "../features/assistant/components/AssistantPanel";
import { useAssistantSession, type AssistantSession } from "../features/assistant/hooks/useAssistantSession";
import { DemoForm } from "../features/forms/components/DemoForm";
import { ReviewList } from "../features/forms/components/ReviewList";
import type { FormStore } from "../features/forms/state/FormStore";
import { ConfirmDialog } from "../shared/components/ConfirmDialog";
import { ErrorBanner } from "../shared/components/ErrorBanner";
import { Spinner } from "../shared/components/Spinner";
import { newId } from "../shared/lib/ids";

const FORM_ID = "project_setup";
const MAX_MESSAGE_CHARS = 8000;

const CONNECTION_TEXT = {
  connecting: "Connecting",
  live: "Live",
  reconnecting: "Reconnecting…",
  closed: "Offline",
};

function RevisionChip({ store }: { store: FormStore }) {
  const state = useSyncExternalStore(store.subscribe, store.getState);
  return (
    <span className="chip-static" title="Form revision: every saved change increases it">
      Rev {state.revision}
      {state.dirtyFieldIds.length > 0 && " · unsaved"}
    </span>
  );
}

function ReviewDialog({
  session,
  open,
  onClose,
}: {
  session: AssistantSession;
  open: boolean;
  onClose: () => void;
}) {
  const store = session.store;
  const state = useSyncExternalStore(store!.subscribe, store!.getState);
  // One idempotency key per review: retries after a network error reuse it, so the server submits once.
  const keyRef = useRef<string>(newId());
  return (
    <ConfirmDialog
      open={open}
      title="Review and submit"
      confirmLabel="Confirm & submit"
      busy={state.submitting}
      onCancel={onClose}
      onConfirm={async () => {
        const result = await session.confirm(keyRef.current);
        if (result) {
          keyRef.current = newId();
          onClose();
        }
      }}
    >
      <p className="dialog__lead">
        Check the details below. Submitting sends the form; it can't be undone here.
      </p>
      <ReviewList schema={store!.schema} values={state.values} />
    </ConfirmDialog>
  );
}

export function App() {
  const session = useAssistantSession(FORM_ID);
  const [tab, setTab] = useState<"chat" | "form">("chat");
  const [reviewOpen, setReviewOpen] = useState(false);
  const [showAllErrors, setShowAllErrors] = useState(false);

  const openReview = async () => {
    const valid = await session.prepareReview();
    setShowAllErrors(!valid);
    if (valid) setReviewOpen(true);
    else setTab("form");
  };

  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar__brand">
          <span className="topbar__mark" aria-hidden="true" />
          <span className="topbar__name">Form Assistant</span>
        </div>
        <div className="topbar__meta">
          {session.store && <RevisionChip store={session.store} />}
          <span className={`conn conn--${session.connection}`}>{CONNECTION_TEXT[session.connection]}</span>
          <button type="button" className="btn btn--small btn--ghost" onClick={() => void session.reset()}>
            New form
          </button>
        </div>
      </header>

      {session.error && (
        <ErrorBanner
          error={session.error}
          onDismiss={session.dismissError}
          onRetry={session.status === "error" ? () => void session.reset() : undefined}
        />
      )}

      {session.status === "loading" && (
        <div className="loading">
          <Spinner label="Opening your form…" />
        </div>
      )}

      {session.status === "ready" && session.store && (
        <>
          <nav className="tabs" aria-label="Panels">
            <button
              type="button"
              className={`tab${tab === "chat" ? " is-on" : ""}`}
              onClick={() => setTab("chat")}
            >
              Chat
            </button>
            <button
              type="button"
              className={`tab${tab === "form" ? " is-on" : ""}`}
              onClick={() => setTab("form")}
            >
              Form
            </button>
          </nav>
          <main className={`workspace workspace--${tab}`}>
            <AssistantPanel
              session={session}
              maxMessageChars={MAX_MESSAGE_CHARS}
              onOpenReview={() => void openReview()}
            />
            <DemoForm
              store={session.store}
              showAllErrors={showAllErrors}
              submission={session.submission}
              onEdited={session.scheduleSave}
              onReview={() => void openReview()}
            />
          </main>
          <ReviewDialog session={session} open={reviewOpen} onClose={() => setReviewOpen(false)} />
        </>
      )}
    </div>
  );
}
