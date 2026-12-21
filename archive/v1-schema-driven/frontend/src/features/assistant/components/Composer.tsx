import { useState, type FormEvent, type KeyboardEvent } from "react";

interface Props {
  disabled: boolean;
  busy: boolean;
  maxLength: number;
  placeholder: string;
  onSend: (text: string) => Promise<void>;
}

export function Composer({ disabled, busy, maxLength, placeholder, onSend }: Props) {
  const [text, setText] = useState("");

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    const value = text.trim();
    if (!value || disabled || busy) return;
    setText("");
    await onSend(value);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submit();
    }
  };

  const remaining = maxLength - text.length;
  return (
    <form className="composer" onSubmit={submit}>
      <label htmlFor="composer-input" className="visually-hidden">
        Message to the assistant
      </label>
      <textarea
        id="composer-input"
        className="composer__input"
        value={text}
        maxLength={maxLength}
        rows={3}
        placeholder={placeholder}
        disabled={disabled}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKeyDown}
      />
      <div className="composer__bar">
        <span className={`composer__count${remaining < 200 ? " composer__count--low" : ""}`}>
          Enter to send · Shift+Enter for a new line{remaining < 200 ? ` · ${remaining} left` : ""}
        </span>
        <button type="submit" className="btn btn--primary" disabled={disabled || busy || !text.trim()}>
          {busy ? "Working…" : "Send"}
        </button>
      </div>
    </form>
  );
}
