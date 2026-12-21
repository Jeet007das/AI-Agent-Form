import { ApiError } from "../../../shared/lib/apiClient";
import { patch, schema } from "../../../tests/fixtures";
import { createReactFormAdapter } from "../adapters/FormAssistantAdapter";
import { DraftSync } from "./draftSync";
import { FormStore, MutationQueue } from "./FormStore";

function setup(revision = 3) {
  const store = new FormStore(schema);
  store.dispatch({ type: "load", revision, values: { project_name: "North" } });
  const save = vi.fn(async (body: { base_revision: number; values: Record<string, unknown> }) => ({
    revision: body.base_revision + 1,
    values: body.values,
    validation: { valid: false, field_errors: {}, row_errors: {}, missing_required: [], rule_violations: [] },
  }));
  const sync = new DraftSync(store, new MutationQueue(), save, vi.fn(), 10);
  const server = { validate: vi.fn(), confirm: vi.fn() };
  const adapter = createReactFormAdapter(store, sync, server);
  return { store, save, sync, adapter, server };
}

const setName = patch(
  [{ op: "set_field", field_id: "project_name", value: "South", source: "conversation" }],
  3,
);

describe("form store and adapter", () => {
  it("manual edits and assistant patches share one state and revision", async () => {
    const { store, adapter } = setup();
    const result = await adapter.applyPatch(setName, 3);
    expect(result).toEqual({ applied: true, newRevision: 4 });
    expect(store.getState().values.project_name).toBe("South");
    expect(store.getState().highlighted).toHaveProperty("project_name");

    store.dispatch({ type: "edit", fieldId: "project_name", value: "Typed" });
    expect(store.getState().dirtyFieldIds).toEqual(["project_name"]);
    expect(store.getState().highlighted).not.toHaveProperty("project_name");
  });

  it("reports a stale patch when the revision moved or edits are unsaved", async () => {
    const { store, adapter } = setup();
    expect(await adapter.applyPatch(setName, 2)).toMatchObject({ applied: false, reason: "stale" });
    store.dispatch({ type: "edit", fieldId: "description", value: "draft" });
    expect(await adapter.applyPatch(setName, 3)).toMatchObject({ applied: false, reason: "stale" });
    expect(store.getState().values.project_name).toBe("North");
  });

  it("rejects an invalid patch atomically", async () => {
    const { store, adapter } = setup();
    const bad = patch(
      [
        { op: "set_field", field_id: "description", value: "fine", source: "conversation" },
        { op: "set_field", field_id: "invented", value: "x", source: "conversation" },
      ],
      3,
    );
    expect(await adapter.applyPatch(bad, 3)).toMatchObject({
      applied: false,
      reason: "invalid",
      rejectedOperations: [1],
    });
    expect(store.getState().values.description).toBeUndefined();
  });

  it("saves edits with the current revision and clears dirty state", async () => {
    const { store, sync, save } = setup();
    store.dispatch({ type: "edit", fieldId: "description", value: "hello" });
    await sync.flush();
    expect(save).toHaveBeenCalledWith({
      base_revision: 3,
      values: { project_name: "North", description: "hello" },
    });
    expect(store.getState()).toMatchObject({ revision: 4, dirtyFieldIds: [] });
  });

  it("retries a stale save once on the server's revision", async () => {
    const { store, sync, save } = setup();
    save.mockRejectedValueOnce(
      new ApiError(409, {
        code: "PATCH_STALE",
        message: "stale",
        details: { expected_revision: 3, actual_revision: 7 },
      }),
    );
    store.dispatch({ type: "edit", fieldId: "description", value: "hello" });
    await sync.flush();
    expect(save).toHaveBeenLastCalledWith(expect.objectContaining({ base_revision: 7 }));
    expect(store.getState().revision).toBe(8);
  });

  it("submits with an idempotency key and the saved revision", async () => {
    const { store, adapter, server } = setup();
    store.dispatch({ type: "edit", fieldId: "description", value: "last edit" });
    await adapter.submit("key-123456789");
    expect(server.confirm).toHaveBeenCalledWith({ idempotency_key: "key-123456789", revision: 4 });
  });

  it("read-only after submission ignores edits", () => {
    const { store } = setup();
    store.dispatch({ type: "setReadOnly", value: true });
    store.dispatch({ type: "edit", fieldId: "project_name", value: "Changed" });
    expect(store.getState().values.project_name).toBe("North");
  });
});
