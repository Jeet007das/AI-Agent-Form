import { Spinner } from "../../../shared/components/Spinner";
import type { AssistantSession } from "../hooks/useAssistantSession";
import { ClarificationCard } from "./ClarificationCard";
import { Composer } from "./Composer";
import { MessageList } from "./MessageList";
import { AppliedPatchNote, PendingPatchCard } from "./PatchSummary";

interface Props {
  session: AssistantSession;
  maxMessageChars: number;
  onOpenReview: () => void;
}

const ACTIVITY_TEXT: Record<string, string> = {
  sending: "Sending…",
  processing: "Reading your message…",
  awaiting_patch: "Waiting for you to check the proposed changes",
};

export function AssistantPanel({ session, maxMessageChars, onOpenReview }: Props) {
  const working = session.activity === "sending" || session.activity === "processing";
  const submitted = Boolean(session.submission);

  return (
    <section className="panel panel--chat" aria-label="Assistant">
      <div className="panel__scroll">
        <MessageList messages={session.messages} onRetry={(m) => void session.retry(m)} />

        {session.lastApplied && !session.confirmPatch && (
          <AppliedPatchNote
            patch={session.lastApplied.patch}
            undone={session.lastApplied.undone}
            onUndo={() => void session.undo()}
          />
        )}
        {session.confirmPatch && (
          <PendingPatchCard
            patch={session.confirmPatch}
            busy={working}
            onApply={() => void session.decidePatch(true)}
            onReject={() => void session.decidePatch(false)}
          />
        )}
        {session.clarification && !session.confirmPatch && !submitted && (
          <ClarificationCard
            clarification={session.clarification}
            disabled={working}
            onSelect={(option) => void session.answer(option)}
          />
        )}
        {session.review && !submitted && !session.confirmPatch && (
          <section className="card card--ready" aria-label="Ready to submit">
            <p className="card__text">Everything required is filled in.</p>
            <button type="button" className="btn btn--primary" onClick={onOpenReview}>
              Review &amp; submit
            </button>
          </section>
        )}
      </div>

      <div className="panel__footer">
        {session.activity !== "idle" && (
          <div className="status-line">
            {working ? (
              <Spinner label={session.activityDetail || ACTIVITY_TEXT[session.activity]} />
            ) : (
              <span>{ACTIVITY_TEXT[session.activity]}</span>
            )}
          </div>
        )}
        <Composer
          disabled={submitted || session.status !== "ready"}
          busy={working}
          maxLength={maxMessageChars}
          placeholder={
            submitted
              ? "This form has been submitted."
              : session.clarification
                ? "Type your answer…"
                : "Describe the project, or correct anything in the form…"
          }
          onSend={session.send}
        />
      </div>
    </section>
  );
}
