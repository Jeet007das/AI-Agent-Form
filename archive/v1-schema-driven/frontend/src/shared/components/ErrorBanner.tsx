import type { UiError } from "../../features/assistant/hooks/useAssistantSession";

interface Props {
  error: UiError;
  onDismiss: () => void;
  onRetry?: () => void;
}

export function ErrorBanner({ error, onDismiss, onRetry }: Props) {
  return (
    <div className="error-banner" role="alert">
      <div className="error-banner__text">
        <strong>{error.message}</strong>
        {error.correlationId && (
          <span className="error-banner__ref">Reference {error.correlationId.slice(0, 8)}</span>
        )}
      </div>
      <div className="error-banner__actions">
        {error.retryable && onRetry && (
          <button type="button" className="btn btn--small" onClick={onRetry}>
            Try again
          </button>
        )}
        <button
          type="button"
          className="btn btn--small btn--ghost"
          onClick={onDismiss}
          aria-label="Dismiss error"
        >
          Dismiss
        </button>
      </div>
    </div>
  );
}
