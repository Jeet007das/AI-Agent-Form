import { useEffect, useRef } from "react";
import type { ChatMessage } from "../hooks/useAssistantSession";

interface Props {
  messages: ChatMessage[];
  onRetry: (message: ChatMessage) => void;
}

const time = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });

export function MessageList({ messages, onRetry }: Props) {
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length]);

  if (!messages.length) {
    return (
      <div className="messages messages--empty">
        <p className="messages__intro">
          Describe the project in your own words. For example:{" "}
          <em>
            "Set up a survey project called North Field Survey, 10 January to 20 February, in the North Sea.
            Priya Nair owns it."
          </em>
        </p>
        <p className="messages__intro messages__intro--muted">
          I'll fill in the form on the right, ask about anything missing or unclear, and nothing is submitted
          until you confirm.
        </p>
      </div>
    );
  }

  return (
    <ol className="messages" aria-live="polite" aria-label="Conversation">
      {messages.map((m) => (
        <li key={m.message_id} className={`message message--${m.role}${m.failed ? " message--failed" : ""}`}>
          {/* Rendered as text: React escapes it, so model or user text can never inject HTML. */}
          <p className="message__text">{m.content}</p>
          <span className="message__meta">
            {m.pending ? "Sending…" : m.created_at ? time.format(new Date(m.created_at)) : ""}
            {m.failed && (
              <button type="button" className="link-button" onClick={() => onRetry(m)}>
                Not sent · Retry
              </button>
            )}
          </span>
        </li>
      ))}
      <div ref={endRef} />
    </ol>
  );
}
