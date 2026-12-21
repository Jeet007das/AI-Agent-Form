// The chat panel: a Web Component with its own shadow DOM, so host styles and the assistant never collide.
// All text is inserted with textContent; nothing from the model or the page is rendered as HTML.
import type { OptionDesc, TurnResponse } from "./types";

const STYLES = `
:host { all: initial; --ink:#17212b; --muted:#5f6b76; --line:#e4e7eb; --soft:#f5f6f8; --surface:#fff;
  --accent:#0e6b67; --accent-ink:#fff; --accent-soft:#e7f2f1; --warn:#9a5b00; --warn-soft:#fdf3e2; --danger:#b42318;
  font: 14px/1.5 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: var(--ink); }
* { box-sizing: border-box; }
button, textarea { font: inherit; color: inherit; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.launcher { position: fixed; right: max(20px, env(safe-area-inset-right)); bottom: max(20px, env(safe-area-inset-bottom));
  display: inline-flex; align-items: center; gap: 10px; border: 0; border-radius: 999px; padding: 12px 18px 12px 14px;
  background: var(--ink); color: #fff; font-weight: 600; cursor: pointer; box-shadow: 0 10px 30px rgb(16 24 40 / .22); z-index: 2147483000; }
.launcher svg { width: 18px; height: 18px; }
.launcher:hover { transform: translateY(-1px); }
.panel { position: fixed; right: max(16px, env(safe-area-inset-right)); bottom: max(16px, env(safe-area-inset-bottom)); top: 16px;
  width: min(400px, calc(100vw - 32px)); display: flex; flex-direction: column; background: var(--surface);
  border: 1px solid var(--line); border-radius: 16px; box-shadow: 0 24px 60px rgb(16 24 40 / .18); overflow: hidden; z-index: 2147483000; }
.panel[hidden], .launcher[hidden] { display: none; }
header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding: 16px 18px 14px; border-bottom: 1px solid var(--line); }
.title { font-weight: 650; font-size: 15px; letter-spacing: .01em; }
.subtitle { color: var(--muted); font-size: 12.5px; }
.icon-btn { border: 0; background: transparent; border-radius: 8px; width: 32px; height: 32px; cursor: pointer; color: var(--muted); font-size: 18px; }
.icon-btn:hover { background: var(--soft); color: var(--ink); }
.log { flex: 1; overflow-y: auto; padding: 16px 18px; display: flex; flex-direction: column; gap: 12px; background: linear-gradient(var(--surface), var(--soft)); }
.intro { color: var(--muted); font-size: 13.5px; }
.intro strong { color: var(--ink); font-weight: 600; }
.msg { max-width: 92%; padding: 9px 13px; border-radius: 14px; white-space: pre-wrap; overflow-wrap: anywhere; }
.msg.user { align-self: flex-end; background: var(--ink); color: #fff; border-bottom-right-radius: 4px; }
.msg.assistant { align-self: flex-start; background: var(--surface); border: 1px solid var(--line); border-bottom-left-radius: 4px; }
.msg.error { border-color: #f3c7c2; background: #fdf0ee; color: var(--danger); }
.block { align-self: stretch; border: 1px solid var(--line); border-radius: 12px; background: var(--surface); padding: 10px 12px; }
.block h4 { margin: 0 0 6px; font-size: 11px; letter-spacing: .08em; text-transform: uppercase; color: var(--muted); font-weight: 650; }
.block ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
.block li { display: flex; gap: 8px; align-items: baseline; font-size: 13.5px; }
.block li .k { color: var(--muted); min-width: 0; }
.block li .v { font-weight: 550; overflow-wrap: anywhere; }
.mark { width: 16px; flex: none; text-align: center; font-weight: 700; }
.ok .mark { color: var(--accent); } .bad .mark { color: var(--warn); }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { border: 1px solid var(--line); background: var(--surface); border-radius: 999px; padding: 4px 10px; cursor: pointer; font-size: 13px; }
.chip:hover { border-color: var(--accent); color: var(--accent); }
.choices { display: grid; gap: 6px; }
.choice { text-align: left; border: 1px solid var(--line); background: var(--surface); border-radius: 10px; padding: 8px 12px; cursor: pointer; }
.choice:hover:not(:disabled) { border-color: var(--accent); background: var(--accent-soft); }
.choice:disabled { opacity: .5; cursor: default; }
.choice .d { display: block; color: var(--muted); font-size: 12.5px; }
.review { align-self: stretch; display: flex; flex-direction: column; gap: 10px; align-items: flex-start; padding: 12px 14px; border-radius: 12px; background: var(--accent-soft); color: #0b4f4c; font-size: 13.5px; }
.review-btn { border: 0; border-radius: 10px; padding: 8px 14px; background: var(--accent); color: var(--accent-ink); font-weight: 600; cursor: pointer; }
.busy { display: flex; align-items: center; gap: 10px; color: var(--muted); font-size: 13px; }
.dot { width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--line); border-top-color: var(--accent); animation: spin .8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
footer { border-top: 1px solid var(--line); padding: 12px 14px 14px; background: var(--surface); }
form { display: flex; gap: 8px; align-items: flex-end; }
textarea { flex: 1; resize: none; min-height: 44px; max-height: 140px; border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px; background: var(--soft); }
textarea:focus { background: var(--surface); }
.send { border: 0; border-radius: 12px; height: 44px; padding: 0 16px; background: var(--accent); color: var(--accent-ink); font-weight: 600; cursor: pointer; }
.send:disabled { opacity: .45; cursor: default; }
.fine { margin-top: 8px; color: var(--muted); font-size: 11.5px; text-align: center; }
.avatar { width: 34px; height: 34px; border-radius: 10px; flex: none; display: grid; place-items: center; color: #fff;
  background: linear-gradient(135deg, #2bb3a8, #0e6b67); box-shadow: 0 6px 16px rgb(14 107 103 / .28); }
.avatar svg { width: 18px; height: 18px; }
.head { display: flex; gap: 12px; align-items: center; }
.status { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); }
.status::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: #22a06b; }
.suggest { display: grid; gap: 6px; }
.suggest-title { font-size: 11px; letter-spacing: .08em; text-transform: uppercase; color: var(--muted); font-weight: 650; }
.suggestion { text-align: left; border: 1px dashed #b9cfcd; background: var(--accent-soft); color: #0b4f4c; border-radius: 10px;
  padding: 8px 12px; cursor: pointer; font-size: 13px; }
.suggestion:hover { border-style: solid; border-color: var(--accent); }
/* Docked: a column of the host page (no overlay), always open. */
:host([docked]) { display: block; height: 100%; }
:host([docked]) .launcher, :host([docked]) .close { display: none; }
:host([docked]) .panel { position: relative; inset: auto; width: 100%; height: 100%; z-index: auto;
  box-shadow: 0 1px 2px rgb(16 24 40 / .04), 0 12px 32px rgb(16 24 40 / .06); }
:host([docked]) .panel[hidden] { display: flex; }
@media (prefers-reduced-motion: reduce) { .dot { animation: none; } .launcher:hover { transform: none; } }
`;

const ICON = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z"/><path d="M8.5 11h7M8.5 14h4"/></svg>`;

export interface PanelHandlers {
  onSend: (text: string) => void;
  onChoose: (questionId: string, option: OptionDesc) => void;
  onFocusField: (label: string) => void;
}

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export class AssistantPanel extends HTMLElement {
  private handlers: PanelHandlers | null = null;
  private log!: HTMLElement;
  private input!: HTMLTextAreaElement;
  private sendButton!: HTMLButtonElement;
  private busyLine: HTMLElement | null = null;
  private launcher!: HTMLButtonElement;
  private panel!: HTMLElement;
  private working = false;

  connectedCallback(): void {
    if (this.shadowRoot) return;
    const shadow = this.attachShadow({ mode: "open" });
    const style = el("style");
    style.textContent = STYLES;
    this.launcher = el("button", "launcher");
    this.launcher.type = "button";
    this.launcher.innerHTML = ICON; // static, trusted markup
    this.launcher.append(el("span", "", "Fill with assistant"));
    this.launcher.addEventListener("click", () => this.open());

    this.panel = el("section", "panel");
    this.panel.hidden = true;
    this.panel.setAttribute("role", "dialog");
    this.panel.setAttribute("aria-label", "Form assistant");
    const docked = this.hasAttribute("docked");
    if (docked) this.panel.setAttribute("role", "complementary");
    const header = el("header");
    const heading = el("div", "head");
    const avatar = el("div", "avatar");
    avatar.innerHTML = ICON; // static, trusted markup
    const titles = el("div");
    titles.append(el("div", "title", this.getAttribute("heading") ?? "Form assistant"));
    titles.append(el("div", "status", "Fills this form with you · you review and submit"));
    heading.append(avatar, titles);
    const close = el("button", "icon-btn close", "×");
    close.type = "button";
    close.setAttribute("aria-label", "Close assistant");
    close.addEventListener("click", () => this.close());
    header.append(heading, close);

    this.log = el("div", "log");
    this.log.setAttribute("aria-live", "polite");
    const intro = el("p", "intro");
    intro.append(
      el("strong", "", "Tell me what to fill in, in your own words. "),
      document.createTextNode(
        "I read the fields on this page, fill the ones you describe, and ask about anything missing or unclear. I never press Submit.",
      ),
    );
    this.log.append(intro);
    const suggestions = (this.getAttribute("suggestions") ?? "").split("\n").filter((t) => t.trim());
    if (suggestions.length) {
      const box = el("div", "suggest");
      box.append(el("div", "suggest-title", "Try saying"));
      for (const text of suggestions.slice(0, 4)) {
        const chip = el("button", "suggestion", text);
        chip.type = "button";
        chip.addEventListener("click", () => {
          this.input.value = text;
          this.syncSend();
          this.input.focus();
        });
        box.append(chip);
      }
      this.log.append(box);
    }

    const footer = el("footer");
    const form = el("form");
    this.input = el("textarea");
    this.input.rows = 1;
    this.input.placeholder = "Describe what to fill in…";
    this.input.setAttribute("aria-label", "Message to the assistant");
    this.input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        form.requestSubmit();
      }
    });
    this.input.addEventListener("input", () => this.syncSend());
    this.sendButton = el("button", "send", "Send");
    this.sendButton.type = "submit";
    this.sendButton.disabled = true;
    form.append(this.input, this.sendButton);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const text = this.input.value.trim();
      if (!text || this.working) return;
      this.input.value = "";
      this.syncSend();
      this.handlers?.onSend(text);
    });
    footer.append(form, el("div", "fine", "The assistant never submits. Your form's own Submit button stays yours."));
    this.panel.append(header, this.log, footer);
    shadow.append(style, this.launcher, this.panel);
    if (docked) {
      this.panel.hidden = false;
      this.launcher.hidden = true;
    }
  }

  configure(handlers: PanelHandlers): void {
    this.handlers = handlers;
  }

  open(): void {
    this.panel.hidden = false;
    this.launcher.hidden = true;
    this.input.focus();
  }

  close(): void {
    if (this.hasAttribute("docked")) return; // part of the page: nothing to close
    this.panel.hidden = true;
    this.launcher.hidden = false;
    this.launcher.focus();
  }

  private syncSend(): void {
    this.sendButton.disabled = this.working || !this.input.value.trim();
  }

  private push(node: HTMLElement): void {
    this.log.append(node);
    this.log.scrollTop = this.log.scrollHeight;
  }

  addUser(text: string): void {
    this.push(el("div", "msg user", text));
  }

  setBusy(text: string | null): void {
    this.working = text !== null;
    this.syncSend();
    this.busyLine?.remove();
    this.busyLine = null;
    if (text) {
      this.busyLine = el("div", "busy");
      this.busyLine.setAttribute("role", "status");
      this.busyLine.append(el("span", "dot"), el("span", "", text));
      this.push(this.busyLine);
    }
  }

  showError(message: string): void {
    this.setBusy(null);
    this.push(el("div", "msg assistant error", message));
  }

  showResponse(response: TurnResponse): void {
    this.setBusy(null);
    this.log.querySelectorAll<HTMLButtonElement>(".choice").forEach((b) => (b.disabled = true));
    if (response.message) this.push(el("div", "msg assistant", response.message));
    const summary = response.summary;
    if (summary?.applied.length) {
      const block = el("div", "block ok");
      block.append(el("h4", "", "Filled in"));
      const list = el("ul");
      for (const item of summary.applied) {
        const li = el("li");
        li.append(el("span", "mark", "✓"), el("span", "k", `${item.label}:`), el("span", "v", item.value));
        list.append(li);
      }
      block.append(list);
      this.push(block);
    }
    if (summary?.failed.length) {
      const block = el("div", "block bad");
      block.append(el("h4", "", "Not filled"));
      const list = el("ul");
      for (const item of summary.failed) {
        const li = el("li");
        li.append(el("span", "mark", "!"), el("span", "k", `${item.label}:`), el("span", "v", item.reason));
        list.append(li);
      }
      block.append(list);
      this.push(block);
    }
    const question = response.question;
    if (question?.options.length) {
      const choices = el("div", "choices");
      for (const option of question.options) {
        const button = el("button", "choice");
        button.type = "button";
        button.append(el("span", "", option.label));
        if (option.detail) button.append(el("span", "d", option.detail));
        button.addEventListener("click", () => this.handlers?.onChoose(question.question_id, option));
        choices.append(button);
      }
      this.push(choices);
    }
    if (summary?.missing_required.length) {
      const block = el("div", "block");
      block.append(el("h4", "", "Still needed"));
      const chips = el("div", "chips");
      for (const label of summary.missing_required) {
        const chip = el("button", "chip", label);
        chip.type = "button";
        chip.title = "Go to this field";
        chip.addEventListener("click", () => this.handlers?.onFocusField(label));
        chips.append(chip);
      }
      block.append(chips);
      this.push(block);
    }
    if (response.status === "review") {
      const review = el("div", "review");
      review.append(
        el("span", "", "Review the form, then press its Submit button yourself. The form will run its own checks."),
      );
      if (!this.hasAttribute("docked")) {
        // A floating panel covers part of the page: hand the screen back so the host's Submit button is reachable.
        const done = el("button", "review-btn", "Close and review the form");
        done.type = "button";
        done.addEventListener("click", () => this.close());
        review.append(done);
      }
      this.push(review);
    }
  }
}

export function definePanel(): void {
  if (!customElements.get("form-assistant")) customElements.define("form-assistant", AssistantPanel);
}
