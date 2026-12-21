// Orchestrates one assistant session: resume or create, SSE events, patch apply/ack, clarification answers,
// undo, review and explicit confirmation. The React form state lives in FormStore; this hook drives it.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  Clarification,
  FormPatch,
  FormSchema,
  MessageView,
  PatchOperation,
  ReviewLine,
  SessionView,
  SubmissionResult,
} from "../../../shared/api/types";
import { ApiError } from "../../../shared/lib/apiClient";
import { newId } from "../../../shared/lib/ids";
import { logger } from "../../../shared/lib/logger";
import { connectSse, type ConnectionState } from "../../../shared/lib/sse";
import { createReactFormAdapter, type FormAssistantAdapter } from "../../forms/adapters/FormAssistantAdapter";
import { DraftSync } from "../../forms/state/draftSync";
import { FormStore, MutationQueue } from "../../forms/state/FormStore";
import { invertPatch, validatePatch } from "../../forms/state/patchEngine";
import { assistantApi } from "../api/assistantApi";

export type AssistantActivity = "idle" | "sending" | "processing" | "awaiting_patch";

export interface ChatMessage extends MessageView {
  pending?: boolean;
  failed?: boolean;
}

export interface AppliedPatch {
  patch: FormPatch;
  inverse: PatchOperation[];
  undone: boolean;
}

export interface UiError {
  code: string;
  message: string;
  retryable: boolean;
  correlationId?: string | null;
}

export interface AssistantSession {
  status: "loading" | "ready" | "error";
  sessionId: string | null;
  schema: FormSchema | null;
  store: FormStore | null;
  adapter: FormAssistantAdapter | null;
  messages: ChatMessage[];
  activity: AssistantActivity;
  activityDetail: string;
  connection: ConnectionState;
  clarification: Clarification | null;
  confirmPatch: FormPatch | null;
  lastApplied: AppliedPatch | null;
  review: { revision: number; summary: ReviewLine[] } | null;
  submission: SubmissionResult | null;
  error: UiError | null;
  send: (text: string) => Promise<void>;
  retry: (message: ChatMessage) => Promise<void>;
  answer: (option: { value: string; label: string }) => Promise<void>;
  decidePatch: (apply: boolean) => Promise<void>;
  undo: () => Promise<void>;
  scheduleSave: () => void;
  prepareReview: () => Promise<boolean>;
  confirm: (idempotencyKey: string) => Promise<SubmissionResult | null>;
  dismissError: () => void;
  reset: () => Promise<void>;
}

const storageKey = (formId: string) => `afa.session.${formId}`;

function toUiError(error: unknown): UiError {
  if (error instanceof ApiError) {
    return {
      code: error.code,
      message: error.message,
      retryable: error.retryable,
      correlationId: error.correlationId,
    };
  }
  return { code: "UNKNOWN", message: "Something went wrong.", retryable: true };
}

function readStorage(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    // private mode or storage disabled: the session just won't survive a reload
  }
}

export function useAssistantSession(formId: string): AssistantSession {
  const [status, setStatus] = useState<AssistantSession["status"]>("loading");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [schema, setSchema] = useState<FormSchema | null>(null);
  const [store, setStore] = useState<FormStore | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [activity, setActivity] = useState<AssistantActivity>("idle");
  const [activityDetail, setActivityDetail] = useState("");
  const [connection, setConnection] = useState<ConnectionState>("connecting");
  const [clarification, setClarification] = useState<Clarification | null>(null);
  const [confirmPatch, setConfirmPatch] = useState<FormPatch | null>(null);
  const [lastApplied, setLastApplied] = useState<AppliedPatch | null>(null);
  const [review, setReview] = useState<AssistantSession["review"]>(null);
  const [submission, setSubmission] = useState<SubmissionResult | null>(null);
  const [error, setError] = useState<UiError | null>(null);
  const [generation, setGeneration] = useState(0);
  const [sync, setSync] = useState<DraftSync | null>(null);

  const queueRef = useRef(new MutationQueue());
  const syncRef = useRef<DraftSync | null>(null);
  const handledPatches = useRef(new Set<string>());
  const sessionRef = useRef<string | null>(null);
  const lastEventRef = useRef(0);
  const pendingAutoPatch = useRef<FormPatch | null>(null);

  const adapter = useMemo(() => {
    if (!store || !sessionId || !sync) return null;
    return createReactFormAdapter(store, sync, {
      validate: () => assistantApi.validate(sessionId),
      confirm: (body) => assistantApi.confirm(sessionId, body),
    });
  }, [store, sessionId, sync]);

  const applyView = useCallback((view: SessionView, formStore: FormStore) => {
    formStore.dispatch({
      type: "load",
      revision: view.revision,
      values: view.values,
      readOnly: view.status === "submitted",
    });
    setMessages(view.messages);
    setClarification(view.clarification ?? null);
    setReview(view.review ? { revision: view.revision, summary: view.review } : null);
    setSubmission(view.submission ?? null);
    setConfirmPatch(view.pending_patch?.requires_confirmation ? view.pending_patch : null);
    setActivity(
      view.busy ? "processing" : view.pending_patch?.requires_confirmation ? "awaiting_patch" : "idle",
    );
  }, []);

  // ---- patch handling ----
  const ack = useCallback(
    async (
      patch: FormPatch,
      body: {
        applied: boolean;
        reason: "applied" | "stale" | "rejected" | "invalid";
        new_revision?: number;
        rejected_operations?: number[];
      },
    ) => {
      const sid = sessionRef.current;
      if (!sid) return;
      try {
        const result = await queueRef.current.enqueue(() =>
          assistantApi.ackPatch(sid, { patch_id: patch.patch_id, rejected_operations: [], ...body }),
        );
        if (body.applied && result.status !== "applied" && store) {
          // The server could not apply what the browser applied (another tab changed the form). Resync.
          logger.warn("patch_ack_mismatch", { status: result.status });
          applyView(await assistantApi.getSession(sid), store);
        }
      } catch (err) {
        if (err instanceof ApiError && err.code === "PATCH_NOT_PENDING") return; // superseded meanwhile
        setError(toUiError(err));
      }
    },
    [applyView, store],
  );

  const applyAndAck = useCallback(
    async (patch: FormPatch) => {
      if (!store || !adapter || !syncRef.current) return;
      await syncRef.current.flush();
      const before = structuredClone(store.getState().values);
      const result = await adapter.applyPatch(patch, patch.base_revision);
      setConfirmPatch(null);
      if (result.applied) {
        setLastApplied({ patch, inverse: invertPatch(before, patch), undone: false });
        await ack(patch, { applied: true, reason: "applied", new_revision: result.newRevision });
      } else {
        logger.info("patch_not_applied", { reason: result.reason });
        await ack(patch, {
          applied: false,
          reason: result.reason,
          rejected_operations: result.rejectedOperations,
        });
      }
    },
    [ack, adapter, store],
  );

  const onPatchReady = useCallback(
    (patch: FormPatch) => {
      if (handledPatches.current.has(patch.patch_id)) return;
      handledPatches.current.add(patch.patch_id);
      setClarification(null);
      setReview(null);
      if (patch.requires_confirmation) {
        setConfirmPatch(patch);
        setActivity("awaiting_patch");
      } else {
        void applyAndAck(patch);
      }
    },
    [applyAndAck],
  );

  // ---- bootstrap: resume the stored session or create a new one ----
  useEffect(() => {
    let cancelled = false;
    (async () => {
      setStatus("loading");
      try {
        const formSchema = await assistantApi.getSchema(formId);
        const formStore = new FormStore(formSchema);
        let view: SessionView | null = null;
        const stored = readStorage(storageKey(formId));
        if (stored) {
          try {
            view = await assistantApi.getSession(stored);
          } catch (err) {
            if (!(err instanceof ApiError && err.status === 404)) throw err;
          }
        }
        if (!view) {
          const created = await assistantApi.createSession(formId);
          // A superseded bootstrap (React StrictMode runs effects twice) must not overwrite the stored id.
          if (cancelled) return;
          writeStorage(storageKey(formId), created.session_id);
          view = await assistantApi.getSession(created.session_id);
        }
        if (cancelled) return;
        const sid = view.session_id;
        sessionRef.current = sid;
        syncRef.current?.dispose();
        const draftSync = new DraftSync(
          formStore,
          queueRef.current,
          (body) => assistantApi.saveDraft(sid, body),
          (err) => setError(toUiError(err)),
        );
        syncRef.current = draftSync;
        setSync(draftSync);
        handledPatches.current = new Set();
        applyView(view, formStore);
        setSchema(formSchema);
        setStore(formStore);
        setSessionId(sid);
        setLastApplied(null);
        setStatus("ready");
        lastEventRef.current = view.last_event_id;
        if (view.pending_patch && !view.pending_patch.requires_confirmation)
          pendingAutoPatch.current = view.pending_patch;
      } catch (err) {
        if (!cancelled) {
          setError(toUiError(err));
          setStatus("error");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [formId, generation, applyView]);

  // A patch that was waiting when the page loaded is applied once the adapter exists.
  useEffect(() => {
    if (adapter && pendingAutoPatch.current) {
      const patch = pendingAutoPatch.current;
      pendingAutoPatch.current = null;
      onPatchReady(patch);
    }
  }, [adapter, onPatchReady]);

  // ---- live events ----
  useEffect(() => {
    if (!sessionId || !adapter) return;
    const close = connectSse({
      path: `/api/v1/sessions/${encodeURIComponent(sessionId)}/events`,
      lastEventId: lastEventRef.current,
      onState: setConnection,
      onMessage: (message) => {
        if (message.id !== null) lastEventRef.current = message.id;
        let data: Record<string, unknown>;
        try {
          data = JSON.parse(message.data) as Record<string, unknown>;
        } catch {
          return;
        }
        switch (message.event) {
          case "status": {
            const state = data.state as string;
            if (state === "processing") setActivity("processing");
            else if (state === "awaiting_patch") setActivity("awaiting_patch");
            else setActivity((current) => (current === "awaiting_patch" ? current : "idle"));
            setActivityDetail((data.detail as string) ?? "");
            break;
          }
          case "assistant_message":
            setMessages((list) =>
              list.some((m) => m.message_id === data.message_id)
                ? list
                : [...list, data as unknown as ChatMessage],
            );
            break;
          case "clarification":
            setClarification(data as unknown as Clarification);
            break;
          case "patch_ready":
            onPatchReady(data.patch as FormPatch);
            break;
          case "patch_superseded":
            setConfirmPatch((current) => (current?.patch_id === data.patch_id ? null : current));
            break;
          case "review":
            setReview(data as unknown as { revision: number; summary: ReviewLine[] });
            setClarification(null);
            break;
          case "submitted":
            setSubmission({
              ...(data as unknown as SubmissionResult),
              status: "accepted",
              idempotent_replay: false,
            });
            store?.dispatch({ type: "setReadOnly", value: true });
            break;
          case "error":
            setError({
              code: String(data.code),
              message: String(data.message),
              retryable: Boolean(data.retryable),
            });
            break;
          case "done":
            setActivity((current) => (current === "awaiting_patch" ? current : "idle"));
            setActivityDetail("");
            break;
        }
      },
    });
    return close;
  }, [sessionId, adapter, onPatchReady, store]);

  // ---- actions ----
  const post = useCallback(
    async (text: string, clientId: string, selected?: { clarification_id: string; value: string }) => {
      const sid = sessionRef.current;
      if (!sid) return;
      setActivity("sending");
      setError(null);
      try {
        await syncRef.current?.flush();
        const accepted = await assistantApi.sendTurn(sid, {
          message: text,
          client_message_id: clientId,
          ...(selected ? { selected_option: selected } : {}),
        });
        setMessages((list) =>
          list.map((m) =>
            m.message_id === clientId ? { ...m, message_id: accepted.message_id, pending: false } : m,
          ),
        );
        setActivity("processing");
      } catch (err) {
        setMessages((list) =>
          list.map((m) => (m.message_id === clientId ? { ...m, pending: false, failed: true } : m)),
        );
        setActivity("idle");
        setError(toUiError(err));
      }
    },
    [],
  );

  const send = useCallback(
    async (text: string) => {
      const trimmed = text.trim();
      if (!trimmed || activity === "sending" || activity === "processing") return;
      const clientId = newId();
      setMessages((list) => [
        ...list,
        {
          message_id: clientId,
          role: "user",
          content: trimmed,
          created_at: new Date().toISOString(),
          pending: true,
        },
      ]);
      await post(trimmed, clientId);
    },
    [activity, post],
  );

  const retry = useCallback(
    async (message: ChatMessage) => {
      setMessages((list) =>
        list.map((m) => (m.message_id === message.message_id ? { ...m, failed: false, pending: true } : m)),
      );
      await post(message.content, message.message_id);
    },
    [post],
  );

  const answer = useCallback(
    async (option: { value: string; label: string }) => {
      if (!clarification || activity === "sending" || activity === "processing") return;
      const clientId = newId();
      setMessages((list) => [
        ...list,
        {
          message_id: clientId,
          role: "user",
          content: option.label,
          created_at: new Date().toISOString(),
          pending: true,
        },
      ]);
      setClarification(null);
      await post(option.label, clientId, {
        clarification_id: clarification.clarification_id,
        value: option.value,
      });
    },
    [activity, clarification, post],
  );

  const decidePatch = useCallback(
    async (apply: boolean) => {
      const patch = confirmPatch;
      if (!patch) return;
      setActivity("processing");
      if (apply) await applyAndAck(patch);
      else {
        setConfirmPatch(null);
        await ack(patch, { applied: false, reason: "rejected" });
      }
    },
    [ack, applyAndAck, confirmPatch],
  );

  const undo = useCallback(async () => {
    if (!store || !lastApplied || lastApplied.undone) return;
    const state = store.getState();
    const check = validatePatch(store.schema, state.values, {
      ...lastApplied.patch,
      operations: lastApplied.inverse,
    });
    if (!check.ok) {
      setError({
        code: "UNDO_NOT_POSSIBLE",
        message: "The form changed since then, so that update can't be undone.",
        retryable: false,
      });
      return;
    }
    store.dispatch({ type: "applyLocalOperations", operations: lastApplied.inverse });
    setLastApplied({ ...lastApplied, undone: true });
    await syncRef.current?.flush();
  }, [lastApplied, store]);

  const scheduleSave = useCallback(() => {
    syncRef.current?.schedule();
    setReview(null);
  }, []);

  const prepareReview = useCallback(async () => {
    if (!adapter) return false;
    try {
      const result = await adapter.validate();
      return result.valid;
    } catch (err) {
      setError(toUiError(err));
      return false;
    }
  }, [adapter]);

  const confirm = useCallback(
    async (idempotencyKey: string) => {
      if (!adapter || !store) return null;
      store.dispatch({ type: "setSubmitting", value: true });
      try {
        const result = await adapter.submit(idempotencyKey);
        setSubmission(result);
        store.dispatch({ type: "setReadOnly", value: true });
        return result;
      } catch (err) {
        setError(toUiError(err));
        return null;
      } finally {
        store.dispatch({ type: "setSubmitting", value: false });
      }
    },
    [adapter, store],
  );

  const reset = useCallback(async () => {
    writeStorage(storageKey(formId), null);
    setMessages([]);
    setError(null);
    setGeneration((g) => g + 1);
  }, [formId]);

  return {
    status,
    sessionId,
    schema,
    store,
    adapter,
    messages,
    activity,
    activityDetail,
    connection,
    clarification,
    confirmPatch,
    lastApplied,
    review,
    submission,
    error,
    send,
    retry,
    answer,
    decidePatch,
    undo,
    scheduleSave,
    prepareReview,
    confirm,
    dismissError: () => setError(null),
    reset,
  };
}
