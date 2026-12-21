// Public entry point: mountAssistant({ root, apiBase, adapters, grids }) on an explicitly approved form root.
import { AssistantClient, AssistantError, newId, type AuthProvider } from "./client";
import { Executor, settle } from "./executor";
import { AssistantPanel, definePanel } from "./panel";
import { defaultAdapters, Registry } from "./registry";
import type { Action, ControlAdapter, GridRegistration, OptionDesc, Snapshot, TurnResponse } from "./types";

export * from "./types";
export { comboboxAdapter } from "./adapters/combobox";
export { checkboxGroupAdapter, nativeAdapter, radioGroupAdapter } from "./adapters/native";
export { defaultAdapters, Registry } from "./registry";
export { Executor, settle } from "./executor";

export interface MountOptions {
  root: HTMLElement;
  apiBase: string;
  adapters?: ControlAdapter[];
  grids?: GridRegistration[];
  authProvider?: AuthProvider;
  heading?: string;
  /** Dock the chat inside this element (a column of the host page) instead of floating over the page. */
  container?: HTMLElement;
  /** Example messages shown as one-click chips. */
  suggestions?: string[];
  /** Maximum action/result round trips for one message (bounded autonomy). */
  maxSteps?: number;
}

export interface AssistantHandle {
  /** Current descriptors, for debugging and the onboarding scanner report. */
  scan(): Snapshot;
  send(message: string): Promise<TurnResponse | null>;
  open(): void;
  destroy(): void;
}

function busyText(actions: Action[], snapshot: Snapshot): string {
  const label = (ref: string) => snapshot.fields.find((f) => f.ref === ref)?.label ?? "a field";
  const first = actions[0];
  if (!first) return "Working…";
  switch (first.op) {
    case "search":
      return `Looking up “${first.query}” in ${label(first.ref)}…`;
    case "add_row":
      return "Adding the row you asked for…";
    default:
      return actions.length > 1 ? `Filling ${actions.length} fields…` : `Filling ${label(first.ref)}…`;
  }
}

export function mountAssistant(options: MountOptions): AssistantHandle {
  definePanel();
  const registry = new Registry(options.root, options.adapters ?? defaultAdapters, options.grids ?? []);
  const executor = new Executor(registry);
  const client = new AssistantClient(options.apiBase.replace(/\/$/, ""), options.authProvider);
  const maxSteps = options.maxSteps ?? 12;
  const panel = document.createElement("form-assistant") as AssistantPanel;
  if (options.heading) panel.setAttribute("heading", options.heading);
  if (options.suggestions?.length) panel.setAttribute("suggestions", options.suggestions.join("\n"));
  if (options.container) {
    panel.setAttribute("docked", "");
    options.container.append(panel);
  } else {
    document.body.append(panel);
  }

  let sessionId: string | null = null;
  let lastSnapshot: Snapshot = registry.snapshot();
  let controller: AbortController | null = null;

  async function run(
    message: string,
    choice?: { question_id: string; option_id: string },
  ): Promise<TurnResponse | null> {
    controller?.abort();
    controller = new AbortController();
    const signal = controller.signal;
    try {
      panel.setBusy("Reading the form…");
      await settle(options.root, 100, 2000);
      lastSnapshot = registry.snapshot();
      let response = await client.turn({
        session_id: sessionId,
        request_id: newId(),
        message,
        choice: choice ?? null,
        snapshot: lastSnapshot,
      });
      sessionId = response.session_id;
      let steps = 0;
      while (response.status === "action" && steps < maxSteps && !signal.aborted) {
        steps += 1;
        panel.setBusy(busyText(response.actions, lastSnapshot));
        const results = await executor.run(response.actions, response.base_revision, signal);
        await settle(options.root);
        lastSnapshot = registry.snapshot();
        response = await client.result(response.turn_id, {
          session_id: sessionId,
          request_id: newId(),
          step: response.step,
          results,
          snapshot: lastSnapshot,
        });
      }
      if (signal.aborted) return null;
      panel.showResponse(response);
      return response;
    } catch (error) {
      if (signal.aborted) return null;
      panel.showError(
        error instanceof AssistantError
          ? error.message
          : "Something went wrong. Nothing else was changed; please try again.",
      );
      return null;
    }
  }

  panel.configure({
    onSend: (text) => {
      panel.addUser(text);
      void run(text);
    },
    onChoose: (questionId: string, option: OptionDesc) => {
      panel.addUser(option.label);
      void run(option.label, { question_id: questionId, option_id: option.id });
    },
    onFocusField: (label) => {
      const field = lastSnapshot.fields.find((f) => f.label === label);
      const control = field ? registry.resolve(field.ref) : null;
      control?.el.scrollIntoView({ block: "center", behavior: "smooth" });
      (control?.el.matches("fieldset, [role=radiogroup], [role=group]")
        ? control.el.querySelector<HTMLElement>("input")
        : control?.el
      )?.focus({ preventScroll: true });
    },
  });

  return {
    scan: () => registry.snapshot(),
    send: (message) => {
      panel.addUser(message);
      return run(message);
    },
    open: () => panel.open(),
    destroy: () => {
      controller?.abort();
      if (sessionId) void client.endSession(sessionId).catch(() => undefined);
      registry.destroy();
      panel.remove();
    },
  };
}
