import type { ErrorBody } from "../api/types";
import { newId } from "./ids";
import { logger } from "./logger";

// Non-secret configuration only. LLM keys live on the server and never in VITE_ variables.
const BASE_URL: string = import.meta.env.VITE_API_BASE_URL ?? "";
const DEV_USER: string = import.meta.env.VITE_DEV_USER ?? "demo-user";
const DEV_TENANT: string = import.meta.env.VITE_DEV_TENANT ?? "demo-tenant";

/** Returns a bearer token in production. In development the backend accepts dev identity headers. */
let tokenProvider: (() => Promise<string | null>) | null = null;
export function setTokenProvider(provider: () => Promise<string | null>): void {
  tokenProvider = provider;
}

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly retryable: boolean;
  readonly details: Record<string, unknown>;
  readonly correlationId: string | null;

  constructor(status: number, body: Partial<ErrorBody>, fallbackCorrelationId: string | null = null) {
    super(body.message ?? "The request failed.");
    this.name = "ApiError";
    this.status = status;
    this.code = body.code ?? "HTTP_ERROR";
    this.retryable = body.retryable ?? status >= 500;
    this.details = (body.details as Record<string, unknown>) ?? {};
    this.correlationId = body.correlation_id ?? fallbackCorrelationId;
  }
}

export function apiUrl(path: string): string {
  return `${BASE_URL}${path}`;
}

export async function authHeaders(): Promise<Record<string, string>> {
  const token = tokenProvider ? await tokenProvider() : null;
  if (token) return { Authorization: `Bearer ${token}` };
  return { "X-Dev-User": DEV_USER, "X-Dev-Tenant": DEV_TENANT };
}

export async function request<T>(
  method: "GET" | "POST" | "PUT",
  path: string,
  body?: unknown,
  options: { signal?: AbortSignal } = {},
): Promise<T> {
  const correlationId = newId();
  let response: Response;
  try {
    response = await fetch(apiUrl(path), {
      method,
      signal: options.signal,
      headers: {
        ...(await authHeaders()),
        "X-Correlation-ID": correlationId,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    logger.warn("network_error", { path, correlationId });
    throw new ApiError(
      0,
      { code: "NETWORK_ERROR", message: "Can't reach the server. Check your connection.", retryable: true },
      correlationId,
    );
  }
  if (!response.ok) {
    let envelope: { error?: Partial<ErrorBody> } = {};
    try {
      envelope = await response.json();
    } catch {
      // non-JSON error body (for example a proxy page)
    }
    const error = new ApiError(response.status, envelope.error ?? {}, correlationId);
    logger.warn("api_error", { path, status: response.status, code: error.code, correlationId });
    throw error;
  }
  return (await response.json()) as T;
}
