import { comboboxAdapter } from "./adapters/combobox";
import { Executor } from "./executor";
import { Registry } from "./registry";
import type { FieldDescriptor } from "./types";

function mount(html: string): HTMLElement {
  document.body.innerHTML = `<main><form id="host" aria-label="Demo form">${html}</form></main>`;
  return document.getElementById("host")!;
}

const byLabel = (fields: FieldDescriptor[], label: string) => fields.find((f) => f.label === label)!;

describe("discovery", () => {
  it("reads labels from label[for], wrapping labels, aria-label, aria-labelledby and legends", () => {
    const root = mount(`
      <label for="a">Project title *</label><input id="a" required maxlength="120">
      <label>Notes <textarea></textarea></label>
      <input aria-label="Delivery duration (days)" type="number" min="1" max="365" value="0">
      <span id="b">Deadline</span><input type="date" aria-labelledby="b">
      <fieldset><legend>Joint venture?</legend>
        <label><input type="radio" name="jv" value="yes"> Yes</label>
        <label><input type="radio" name="jv" value="no" checked> No</label>
      </fieldset>
      <input placeholder="Search" type="text">`);
    const { fields } = new Registry(root).snapshot();
    expect(fields.map((f) => [f.label, f.kind])).toEqual([
      ["Project title", "text"],
      ["Notes", "textarea"],
      ["Delivery duration (days)", "number"],
      ["Deadline", "date"],
      ["Joint venture?", "radio"],
      ["Search", "text"],
    ]);
    expect(byLabel(fields, "Project title")).toMatchObject({ required: true, constraints: { max_length: 120 } });
    expect(byLabel(fields, "Notes").required).toBeNull(); // unknown, not "optional"
    expect(byLabel(fields, "Delivery duration (days)")).toMatchObject({
      value: "0",
      constraints: { min: "1", max: "365" },
    });
    expect(byLabel(fields, "Joint venture?")).toMatchObject({ value: "no", value_label: "No" });
    expect(byLabel(fields, "Search").confidence).toBe("low");
  });

  it("never exposes sensitive, hidden, file or manual-only controls", () => {
    const root = mount(`
      <label>Name <input value="x"></label>
      <label>Password <input type="password" value="secret"></label>
      <label>OTP <input autocomplete="one-time-code"></label>
      <label>Bank account number <input></label>
      <label>Supporting document <input type="file"></label>
      <input type="hidden" name="csrf" value="t">
      <div hidden><label>Hidden field <input></label></div>
      <div style="display:none"><label>Invisible <input></label></div>
      <div data-assistant="manual-only"><label><input type="checkbox"> I certify the declaration</label></div>`);
    const snapshot = new Registry(root).snapshot();
    expect(snapshot.fields.map((f) => f.label)).toEqual(["Name"]);
    expect(snapshot.manual_only).toEqual(["I certify the declaration"]);
    expect(JSON.stringify(snapshot)).not.toContain("secret");
  });

  it("disambiguates duplicate labels with sections and grid rows", () => {
    const root = mount(`
      <section aria-label="Bidder"><label>Organization <input></label></section>
      <section aria-label="Partner"><label>Organization <input></label></section>
      <table aria-label="Equipment"><thead><tr><th>Item</th><th>Quantity</th></tr></thead><tbody>
        <tr data-row-key="r-1"><td><input aria-label="" ></td><td><input type="number" value="12"></td></tr>
        <tr data-row-key="r-2"><td><input></td><td><input type="number"></td></tr>
      </tbody></table>`);
    const { fields } = new Registry(root).snapshot();
    expect(fields.filter((f) => f.label === "Organization").map((f) => f.section)).toEqual(["Bidder", "Partner"]);
    const quantities = fields.filter((f) => f.label === "Quantity");
    expect(quantities.map((f) => f.row)).toEqual([
      { grid: "Equipment", key: "r-1", index: 1 },
      { grid: "Equipment", key: "r-2", index: 2 },
    ]);
    expect(quantities[0]!.value).toBe("12");
  });

  it("keeps refs stable for the same element and bumps the revision on change", async () => {
    const root = mount(
      `<label>City <input></label><select aria-label="State"><option value="">Choose</option><option value="WB">West Bengal</option></select>`,
    );
    const registry = new Registry(root);
    const first = registry.snapshot();
    root.querySelector("input")!.value = "x";
    root.querySelector("input")!.dispatchEvent(new Event("input", { bubbles: true }));
    const second = registry.snapshot();
    expect(second.fields.map((f) => f.ref)).toEqual(first.fields.map((f) => f.ref));
    expect(second.revision).not.toBe(first.revision);
    expect(byLabel(second.fields, "State").options).toEqual([{ id: "WB", label: "West Bengal" }]);
  });

  it("reports checkbox groups as multi-selects and preserves false and empty values", () => {
    const root = mount(`
      <fieldset role="group"><legend>Standards</legend>
        <input data-assistant-ignore aria-label="Filter standards">
        <label><input type="checkbox" value="IS1520" checked> IS 1520</label>
        <label><input type="checkbox" value="ISO9906"> ISO 9906</label>
      </fieldset>
      <label><input type="checkbox"> Requires approval</label>`);
    const { fields } = new Registry(root).snapshot();
    expect(fields.map((f) => f.label)).toEqual(["Standards", "Requires approval"]);
    expect(byLabel(fields, "Standards")).toMatchObject({ kind: "multiselect", value: ["IS1520"] });
    expect(byLabel(fields, "Requires approval").value).toBe(false);
  });
});

describe("executor", () => {
  it("sets values through native setters and events, then verifies the read-back", async () => {
    const root = mount(
      `<label>Title <input id="t"></label><select aria-label="Mode"><option value="">-</option><option value="open">Open</option></select>`,
    );
    const seen: string[] = [];
    root.addEventListener("input", (e) => seen.push(`input:${(e.target as HTMLElement).tagName}`), true);
    root.addEventListener("change", (e) => seen.push(`change:${(e.target as HTMLElement).tagName}`), true);
    const registry = new Registry(root);
    const snap = registry.snapshot();
    const [title, mode] = snap.fields;
    const results = await new Executor(registry).run(
      [
        { id: "a1", op: "set_value", ref: title!.ref, value: "River Pump Upgrade" },
        { id: "a2", op: "select_option", ref: mode!.ref, option_id: "open" },
      ],
      snap.revision,
    );
    expect(results.map((r) => r.status)).toEqual(["applied", "applied"]);
    expect(seen).toEqual(["input:INPUT", "change:INPUT", "input:SELECT", "change:SELECT"]);
    expect((root.querySelector("#t") as HTMLInputElement).value).toBe("River Pump Upgrade");
  });

  it("refuses stale plans, unknown options, read-only fields and repeats", async () => {
    const root = mount(`<label>Title <input></label><label>Currency <input readonly value="INR"></label>
      <select aria-label="Mode"><option value="open">Open</option></select>`);
    const registry = new Registry(root);
    const snap = registry.snapshot();
    const [title, currency, mode] = snap.fields;
    const executor = new Executor(registry);

    const input = root.querySelector("input")!;
    input.value = "typed by the user";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    const stale = await executor.run([{ id: "s1", op: "set_value", ref: title!.ref, value: "x" }], snap.revision);
    expect(stale[0]).toMatchObject({ status: "stale", code: "REVISION_CHANGED" });
    expect(input.value).toBe("typed by the user");

    const fresh = registry.snapshot();
    const results = await executor.run(
      [
        { id: "b1", op: "set_value", ref: currency!.ref, value: "USD" },
        { id: "b2", op: "select_option", ref: mode!.ref, option_id: "invented" },
        { id: "b3", op: "set_value", ref: "f999", value: "x" },
      ],
      fresh.revision,
    );
    expect(results.map((r) => r.code)).toEqual(["NOT_EDITABLE", "OPTION_NOT_AVAILABLE", "STALE_REF"]);
    const replay = await executor.run(
      [{ id: "b1", op: "set_value", ref: currency!.ref, value: "USD" }],
      registry.snapshot().revision,
    );
    expect(replay[0]).toBe(results[0]);
  });

  it("adds grid rows only through the host's registered callback", async () => {
    const root = mount(`<table aria-label="Lines"><tbody id="rows"></tbody></table>`);
    const addRow = vi.fn(() => {
      const row = document.createElement("tr");
      row.dataset.rowKey = `k${document.querySelectorAll("[data-row-key]").length + 1}`;
      row.innerHTML = `<td><input aria-label="Quantity"></td>`;
      document.getElementById("rows")!.append(row);
    });
    const registry = new Registry(root, undefined, [
      { label: "Lines", root: () => document.getElementById("rows"), addRow },
    ]);
    const snap = registry.snapshot();
    expect(snap.grids).toEqual([{ ref: "g1", label: "Lines", columns: [], row_count: 0, can_add_row: true }]);
    const [result] = await new Executor(registry).run([{ id: "g", op: "add_row", grid_ref: "g1" }], snap.revision);
    expect(result).toMatchObject({ status: "applied", observed: { value: "1" } });
    expect(addRow).toHaveBeenCalledTimes(1);
    expect(registry.snapshot().fields[0]).toMatchObject({
      label: "Quantity",
      row: { grid: "Lines", key: "k1", index: 1 },
    });
  });
});

describe("combobox adapter", () => {
  function fakeCombobox(root: HTMLElement, results: Array<{ id: string; label: string; detail: string }>) {
    root.innerHTML = `<label for="org">Bidder organization</label>
      <input id="org" role="combobox" aria-controls="org-list" aria-expanded="false" data-value="">
      <ul id="org-list" role="listbox"></ul>`;
    const input = root.querySelector<HTMLInputElement>("#org")!;
    const list = root.querySelector<HTMLUListElement>("#org-list")!;
    input.addEventListener("input", () => {
      list.setAttribute("aria-busy", "true");
      setTimeout(() => {
        const q = input.value.toLowerCase();
        list.innerHTML =
          results
            .filter((r) => r.label.toLowerCase().includes(q))
            .map(
              (r) =>
                `<li role="option" data-value="${r.id}"><span data-option-label>${r.label}</span><span data-option-detail>${r.detail}</span></li>`,
            )
            .join("") || "<li data-empty>No matches</li>";
        list.removeAttribute("aria-busy");
        input.setAttribute("aria-expanded", "true");
      }, 30);
    });
    list.addEventListener("click", (e) => {
      const option = (e.target as HTMLElement).closest<HTMLElement>("[role=option]")!;
      input.dataset.value = option.dataset.value;
      input.value = option.querySelector("[data-option-label]")!.textContent!;
      input.setAttribute("aria-expanded", "false");
    });
    return input;
  }

  it("searches through the widget and selects a verified result by id", async () => {
    const root = mount("");
    const input = fakeCombobox(root, [
      { id: "ORG-101", label: "Orion Engineering Pvt Ltd", detail: "Kolkata" },
      { id: "ORG-102", label: "Orion Engineering Works", detail: "Pune" },
    ]);
    const registry = new Registry(root);
    const snap = registry.snapshot();
    expect(snap.fields[0]).toMatchObject({ kind: "combobox", value: null, capabilities: ["search", "choose"] });
    const executor = new Executor(registry);
    const [search] = await executor.run([{ id: "s", op: "search", ref: "f1", query: "Orion" }], snap.revision);
    expect(search!.options).toEqual([
      { id: "ORG-101", label: "Orion Engineering Pvt Ltd", detail: "Kolkata" },
      { id: "ORG-102", label: "Orion Engineering Works", detail: "Pune" },
    ]);
    const [chosen] = await executor.run(
      [{ id: "c", op: "choose_result", ref: "f1", option_id: "ORG-102" }],
      registry.snapshot().revision,
    );
    expect(chosen).toMatchObject({
      status: "applied",
      observed: { value: "ORG-102", value_label: "Orion Engineering Works" },
    });
    expect(input.dataset.value).toBe("ORG-102");
  });

  it("reports the data source a widget declares, and only well-formed ones", () => {
    const root = mount("");
    const input = fakeCombobox(root, []);
    expect(new Registry(root).snapshot().fields[0]!.lookup).toBeUndefined();
    input.dataset.lookup = "organizations";
    input.dataset.lookupParent = "WB";
    expect(new Registry(root).snapshot().fields[0]!.lookup).toEqual({ source: "organizations", parent: "WB" });
    input.dataset.lookup = "../organizations?x=1";
    expect(new Registry(root).snapshot().fields[0]!.lookup).toBeUndefined();
    input.dataset.lookup = "districts";
    input.dataset.lookupParent = "W B";
    expect(new Registry(root).snapshot().fields[0]!.lookup).toEqual({ source: "districts" });
  });

  it("hands the widget back unfocused when its search fails", async () => {
    const root = mount("");
    const input = fakeCombobox(root, []);
    const list = root.querySelector<HTMLElement>("#org-list")!;
    input.addEventListener("input", () => setTimeout(() => (list.innerHTML = "<li data-error>Unavailable</li>"), 40));
    await expect(comboboxAdapter.search!(input, "fail")).rejects.toThrow("LOOKUP_FAILED");
    expect(document.activeElement).not.toBe(input);
  });

  it("reports empty results and never selects an id that was not returned", async () => {
    const root = mount("");
    fakeCombobox(root, [{ id: "ORG-1", label: "Delta Infra", detail: "Siliguri" }]);
    const input = root.querySelector<HTMLElement>("#org")!;
    expect(await comboboxAdapter.search!(input, "zzz")).toEqual([]);
    await expect(comboboxAdapter.choose!(input, "ORG-999")).rejects.toThrow("OPTION_NOT_AVAILABLE");
  });
});
