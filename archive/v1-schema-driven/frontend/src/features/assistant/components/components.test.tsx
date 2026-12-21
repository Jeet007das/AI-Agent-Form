import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { patch } from "../../../tests/fixtures";
import { ClarificationCard } from "./ClarificationCard";
import { PendingPatchCard } from "./PatchSummary";

describe("ClarificationCard", () => {
  it("offers the options as one-tap answers", async () => {
    const onSelect = vi.fn();
    render(
      <ClarificationCard
        disabled={false}
        onSelect={onSelect}
        clarification={{
          clarification_id: "c1",
          kind: "ambiguous",
          field_id: "start_date",
          label: "Start date",
          message: "'03/04/2027' could mean more than one date.",
          question: "Which start date did you mean: 4 March 2027 or 3 April 2027?",
          options: [
            { value: "2027-03-04", label: "4 March 2027" },
            { value: "2027-04-03", label: "3 April 2027" },
          ],
        }}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "3 April 2027" }));
    expect(onSelect).toHaveBeenCalledWith({ value: "2027-04-03", label: "3 April 2027" });
  });
});

describe("PendingPatchCard", () => {
  it("shows the old and new value and needs an explicit decision", async () => {
    const onApply = vi.fn();
    const onReject = vi.fn();
    const proposed = patch(
      [{ op: "set_field", field_id: "project_name", value: "Beta", source: "conversation" }],
      2,
      {
        requires_confirmation: true,
        summary: [
          {
            op: "set_field",
            field_id: "project_name",
            label: "Project name",
            before: "Alpha",
            after: "Beta",
            before_display: "Alpha",
            after_display: "Beta",
            overwrite: true,
            destructive: false,
            row_id: null,
          },
        ],
      },
    );
    render(<PendingPatchCard patch={proposed} busy={false} onApply={onApply} onReject={onReject} />);
    expect(screen.getByText("Alpha").tagName).toBe("DEL");
    expect(screen.getByText("Beta").tagName).toBe("INS");
    await userEvent.click(screen.getByRole("button", { name: "Keep current values" }));
    expect(onReject).toHaveBeenCalled();
    expect(onApply).not.toHaveBeenCalled();
  });
});
