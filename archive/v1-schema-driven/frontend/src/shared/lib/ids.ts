export function newId(): string {
  return crypto.randomUUID();
}

/** Row ids are stable identities for table rows; never array indexes. */
export function newRowId(): string {
  return `r_${crypto.randomUUID().replace(/-/g, "").slice(0, 12)}`;
}
