// The host app's own client for its backend.
export interface LookupItem {
  id: string;
  label: string;
  detail?: string | null;
  attrs?: Record<string, string>;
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

export async function submitForm(form: string, release: string, payload: Record<string, unknown>) {
  const response = await fetch(`/host-api/v1/forms/${form}/submit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ release, payload }),
  });
  const body = await response.json().catch(() => ({}));
  return response.ok
    ? { ok: true as const, reference: body.reference as string }
    : {
        ok: false as const,
        fields: (body.error?.details?.fields ?? {}) as Record<string, string>,
        message: (body.error?.message ?? "Submission failed.") as string,
      };
}
