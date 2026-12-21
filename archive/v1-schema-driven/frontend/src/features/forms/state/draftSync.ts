// Saves manual edits to the server (debounced). The server owns revision numbers: a save that lost a
// race gets PATCH_STALE and is retried on the current revision (the user's own edit wins).
import { ApiError } from "../../../shared/lib/apiClient";
import { logger } from "../../../shared/lib/logger";
import type { DraftResponse, FormValues } from "../../../shared/api/types";
import type { FormStore, MutationQueue } from "./FormStore";

export type SaveDraft = (body: { base_revision: number; values: FormValues }) => Promise<DraftResponse>;

export class DraftSync {
  private timer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly store: FormStore,
    private readonly queue: MutationQueue,
    private readonly save: SaveDraft,
    private readonly onError: (error: unknown) => void,
    private readonly delayMs = 600,
  ) {}

  schedule(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.flush(), this.delayMs);
  }

  /** Saves pending edits now. Resolves once the server has them (or the save failed). */
  flush(): Promise<void> {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    return this.queue.enqueue(async () => {
      for (let attempt = 0; attempt < 2; attempt++) {
        const state = this.store.getState();
        if (!state.dirtyFieldIds.length) return;
        try {
          const saved = await this.save({ base_revision: state.revision, values: state.values });
          this.store.dispatch({ type: "synced", revision: saved.revision, editVersion: state.editVersion });
          return;
        } catch (error) {
          const actual =
            error instanceof ApiError && error.code === "PATCH_STALE" ? error.details.actual_revision : null;
          if (typeof actual === "number" && attempt === 0) {
            logger.info("draft_rebased", { from: state.revision, to: actual });
            this.store.dispatch({ type: "synced", revision: actual, editVersion: -1 });
            continue;
          }
          this.onError(error);
          return;
        }
      }
    });
  }

  dispose(): void {
    if (this.timer) clearTimeout(this.timer);
  }
}
