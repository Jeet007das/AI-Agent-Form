// Host pricing in exact integer arithmetic (BigInt), matching the server's Decimal ROUND_HALF_UP rules.
// Quantities keep up to 4 decimals, money 2 decimals, tax rates are basis points.

function toScaled(text: string, decimals: number): bigint | null {
  const match = /^\s*(\d+)(?:\.(\d+))?\s*$/.exec(text.replace(/,/g, ""));
  if (!match) return null;
  const fraction = (match[2] ?? "").padEnd(decimals, "0");
  if (fraction.length > decimals && /[^0]/.test(fraction.slice(decimals))) return null; // too many decimals
  return BigInt(match[1]!) * 10n ** BigInt(decimals) + BigInt(fraction.slice(0, decimals) || "0");
}

function divRoundHalfUp(n: bigint, d: bigint): bigint {
  return (n * 2n + d) / (d * 2n);
}

export function formatCents(cents: bigint): string {
  const sign = cents < 0n ? "-" : "";
  const abs = cents < 0n ? -cents : cents;
  return `${sign}${abs / 100n}.${(abs % 100n).toString().padStart(2, "0")}`;
}

export function display(cents: bigint, currency: string): string {
  const [whole, frac] = formatCents(cents).split(".");
  return `${currency || ""} ${Number(whole).toLocaleString("en-IN")}.${frac}`.trim();
}

export interface Line {
  quantity: string;
  rate: string;
  taxRate: string | null; // e.g. "0.18"
}

/** Line amount in cents, or null while the line is incomplete. */
export function lineAmount(line: Line): bigint | null {
  const quantity = toScaled(line.quantity, 4);
  const rate = toScaled(line.rate, 2);
  if (quantity === null || rate === null) return null;
  return divRoundHalfUp(quantity * rate, 10_000n);
}

export function lineTax(amount: bigint, taxRate: string | null): bigint | null {
  const basis = taxRate === null ? null : toScaled(taxRate, 4);
  return basis === null ? null : divRoundHalfUp(amount * basis, 10_000n);
}

export function totals(lines: Line[], discountType: string, discountRate: string) {
  let taxable = 0n;
  let tax = 0n;
  for (const line of lines) {
    const amount = lineAmount(line);
    const lineTaxValue = amount === null ? null : lineTax(amount, line.taxRate);
    if (amount === null || lineTaxValue === null) continue;
    taxable += amount;
    tax += lineTaxValue;
  }
  let discount = 0n;
  if (discountType === "percent") {
    const rate = toScaled(discountRate, 4);
    if (rate !== null) discount = divRoundHalfUp(taxable * rate, 1_000_000n);
  } else if (discountType === "flat") {
    discount = toScaled(discountRate, 2) ?? 0n;
  }
  return { taxable, discount, tax, grand: taxable - discount + tax };
}
