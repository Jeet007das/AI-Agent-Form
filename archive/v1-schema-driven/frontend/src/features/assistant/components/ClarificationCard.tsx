import type { Clarification } from "../../../shared/api/types";

interface Props {
  clarification: Clarification;
  disabled: boolean;
  onSelect: (option: { value: string; label: string }) => void;
}

const KIND_LABEL: Record<string, string> = {
  ambiguous: "Which one?",
  invalid: "Needs a fix",
  rule: "Doesn't add up",
  missing: "Still needed",
  needs_clarification: "Please confirm",
};

export function ClarificationCard({ clarification, disabled, onSelect }: Props) {
  const options = (clarification.options ?? [])
    .filter((o) => typeof o.value === "string")
    .map((o) => ({ value: o.value as string, label: o.label ?? (o.value as string) }));
  return (
    <section className="card card--question" aria-label="Question from the assistant">
      <header className="card__header">
        <span className="tag">{KIND_LABEL[clarification.kind] ?? "Question"}</span>
        <span className="card__field">{clarification.label}</span>
      </header>
      <p className="card__text">{clarification.question}</p>
      {options.length > 0 ? (
        <div className="choice-row" role="group" aria-label="Answers">
          {options.map((option) => (
            <button
              key={option.value}
              type="button"
              className="chip"
              disabled={disabled}
              onClick={() => onSelect(option)}
            >
              {option.label}
            </button>
          ))}
        </div>
      ) : (
        <p className="card__hint">Answer in the message box below.</p>
      )}
    </section>
  );
}
