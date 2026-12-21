import { apiUrl, authHeaders } from "./apiClient";
import { logger } from "./logger";

export interface SseMessage {
  id: number | null;
  event: string;
  data: string;
}

/** Parses complete SSE messages out of a text buffer and returns the incomplete remainder. */
export function parseSse(buffer: string): { messages: SseMessage[]; rest: string } {
  const normalized = buffer.replace(/\r\n/g, "\n");
  const blocks = normalized.split("\n\n");
  const rest = blocks.pop() ?? "";
  const messages: SseMessage[] = [];
  for (const block of blocks) {
    let id: number | null = null;
    let event = "message";
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      const value = colon === -1 ? "" : line.slice(colon + 1).replace(/^ /, "");
      if (field === "id" && /^\d+$/.test(value)) id = Number(value);
      else if (field === "event") event = value;
      else if (field === "data") data.push(value);
    }
    if (data.length) messages.push({ id, event, data: data.join("\n") });
  }
  return { messages, rest };
}

export type ConnectionState = "connecting" | "live" | "reconnecting" | "closed";

export interface SseOptions {
  path: string;
  lastEventId: number;
  onMessage: (message: SseMessage) => void;
  onState: (state: ConnectionState) => void;
}

/**
 * fetch-based EventSource replacement: sends auth headers, resumes with Last-Event-ID after a drop,
 * and backs off between reconnects. Returns a function that closes the stream.
 */
export function connectSse(options: SseOptions): () => void {
  const controller = new AbortController();
  let lastEventId = options.lastEventId;
  let attempt = 0;

  const run = async () => {
    while (!controller.signal.aborted) {
      options.onState(attempt === 0 ? "connecting" : "reconnecting");
      try {
        const response = await fetch(apiUrl(options.path), {
          headers: {
            ...(await authHeaders()),
            Accept: "text/event-stream",
            "Last-Event-ID": String(lastEventId),
          },
          signal: controller.signal,
        });
        if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`);
        options.onState("live");
        attempt = 0;
        const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += value;
          const parsed = parseSse(buffer);
          buffer = parsed.rest;
          for (const message of parsed.messages) {
            if (message.id !== null) {
              if (message.id <= lastEventId) continue;
              lastEventId = message.id;
            }
            options.onMessage(message);
          }
        }
      } catch (error) {
        if (controller.signal.aborted) break;
        logger.warn("sse_disconnected", { reason: error instanceof Error ? error.message : "unknown" });
      }
      if (controller.signal.aborted) break;
      attempt += 1;
      options.onState("reconnecting");
      const delay = Math.min(10_000, 500 * 2 ** Math.min(attempt, 5)) * (0.5 + Math.random() / 2);
      await new Promise((resolve) => setTimeout(resolve, delay));
    }
    options.onState("closed");
  };
  void run();
  return () => controller.abort();
}
