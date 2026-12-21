// The host app's own client for its backend (lookups and manual submission).
export interface LookupItem {
  id: string;
  label: string;
  detail?: string | null;
}

export async function lookup(
  kind: string,
  params: { q?: string; parent?: string },
  signal?: AbortSignal,
): Promise<LookupItem[]> {
  const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v) as [string, string][]);
  const response = await fetch(`/host-api/v1/lookup/${kind}?${query}`, { signal });
  if (!response.ok) throw new Error(`lookup ${kind} failed (${response.status})`);
  return ((await response.json()) as { items: LookupItem[] }).items;
}

export interface SubmitOutcome {
  ok: boolean;
  reference?: string;
  fields?: Record<string, string>;
  message?: string;
}

export async function submitForm(
  form: string,
  release: string,
  payload: Record<string, unknown>,
): Promise<SubmitOutcome> {
  const response = await fetch(`/host-api/v1/forms/${form}/submit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ release, payload }),
  });
  const body = await response.json().catch(() => ({}));
  if (response.ok) return { ok: true, reference: body.reference };
  return { ok: false, fields: body.error?.details?.fields ?? {}, message: body.error?.message ?? "Submission failed." };
}
