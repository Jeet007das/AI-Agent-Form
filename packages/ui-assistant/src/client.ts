import type { ActionResult, Snapshot, TurnResponse } from "./types";

export class AssistantError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly status: number,
    readonly retryable: boolean,
    readonly correlationId?: string,
  ) {
    super(message);
  }
}

export type AuthProvider = () => Promise<Record<string, string>> | Record<string, string>;

export const newId = (): string =>
  globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;

export class AssistantClient {
  constructor(
    private readonly apiBase: string,
    private readonly auth?: AuthProvider,
    // Matches the gateways' upstream timeout: a local model can take a minute or more per message.
    private readonly timeoutMs = 180_000,
  ) {}

  private async post<T>(path: string, body: unknown, method = "POST"): Promise<T> {
    const correlationId = newId();
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    let response: Response;
    try {
      response = await fetch(`${this.apiBase}${path}`, {
        method,
        headers: { "Content-Type": "application/json", "X-Correlation-ID": correlationId, ...(await this.auth?.()) },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
      });
    } catch {
      if (controller.signal.aborted) {
        throw new AssistantError(
          "TIMEOUT",
          "The assistant took too long to answer. Anything already filled is shown in the form; please try again.",
          0,
          true,
          correlationId,
        );
      }
      throw new AssistantError("NETWORK_ERROR", "The assistant service can't be reached.", 0, true, correlationId);
    } finally {
      clearTimeout(timer);
    }
    if (!response.ok) {
      const envelope = (await response.json().catch(() => ({}))) as {
        error?: { code?: string; message?: string; retryable?: boolean };
      };
      throw new AssistantError(
        envelope.error?.code ?? "HTTP_ERROR",
        envelope.error?.message ?? "The assistant could not complete that.",
        response.status,
        envelope.error?.retryable ?? response.status >= 500,
        correlationId,
      );
    }
    return (response.status === 204 ? undefined : await response.json()) as T;
  }

  turn(body: {
    session_id: string | null;
    request_id: string;
    message: string;
    choice?: { question_id: string; option_id: string } | null;
    snapshot: Snapshot;
  }): Promise<TurnResponse> {
    return this.post("/turn", body);
  }

  result(
    turnId: string,
    body: { session_id: string; request_id: string; step: number; results: ActionResult[]; snapshot: Snapshot },
  ): Promise<TurnResponse> {
    return this.post(`/turns/${encodeURIComponent(turnId)}/result`, body);
  }

  endSession(sessionId: string): Promise<void> {
    return this.post(`/sessions/${encodeURIComponent(sessionId)}`, undefined, "DELETE");
  }
}
