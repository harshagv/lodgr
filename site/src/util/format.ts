// Formatting shared by every section. Figures are rendered at build time, per country.
export type Country = "in" | "au";
export const COUNTRIES: Country[] = ["in", "au"];
export const COUNTRY: Record<Country, string> = { in: "India", au: "Australia" };

const groupers: Record<Country, Intl.NumberFormat> = {
  in: new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
  au: new Intl.NumberFormat("en-AU", { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
};
const symbols: Record<Country, string> = { in: "₹", au: "A$" };

/** "₹4,89,237.68" (Indian grouping) or "A$21,450.00". Amounts arrive as decimal strings. */
export function money(amount: string | number, country: Country): string {
  const n = typeof amount === "number" ? amount : Number(amount);
  const sign = n < 0 ? "−" : "";
  return `${sign}${symbols[country]}${groupers[country].format(Math.abs(n))}`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** "2026-09-01" -> "1 Sep 2026" */
export function day(iso: string): string {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return `${d} ${MONTHS[m - 1]} ${y}`;
}

/** "2026-09-01/2026-09-30" -> "1 Sep 2026 – 30 Sep 2026" */
export function period(p: string): string {
  const [a, b] = p.split("/");
  return b ? `${day(a)} – ${day(b)}` : day(a);
}

/** The page's words for a code. Without words the build stops, so the page never shows a code or "undefined". */
export function wordsFor(words: Record<string, string>, code: string): string {
  if (words[code] === undefined) throw new Error(`The page has no words for "${code}"`);
  return words[code];
}

export const STATUS_LABEL: Record<string, string> = {
  ready: "Ready",
  partial: "Partial",
  not_yet: "Not yet",
  n_a: "Not applicable",
  unverified: "Not verified live",
};
