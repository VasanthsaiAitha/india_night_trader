const currency = new Intl.NumberFormat('en-IN', {
  style: 'currency', currency: 'INR', minimumFractionDigits: 2, maximumFractionDigits: 2,
});
const signedCurrency = new Intl.NumberFormat('en-IN', {
  style: 'currency', currency: 'INR', signDisplay: 'exceptZero',
  minimumFractionDigits: 2, maximumFractionDigits: 2,
});

export function inr(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? currency.format(value) : 'Unavailable';
}

export function signedInr(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? signedCurrency.format(value) : 'Unavailable';
}

export function paiseInr(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? currency.format(value / 100) : 'Unavailable';
}

export function signedPaiseInr(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? signedCurrency.format(value / 100) : 'Unavailable';
}

export function priceInr(paise: number | null | undefined): string {
  return typeof paise === 'number' && Number.isFinite(paise) ? currency.format(paise / 100) : 'Unavailable';
}

export function pct(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? `${value.toFixed(2)}%` : 'Unavailable';
}

export function ratePct(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : 'Unavailable';
}

export function num(value: number | null | undefined, digits = 2): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString('en-IN', { maximumFractionDigits: digits })
    : 'Unavailable';
}

export function text(value: unknown, fallback = 'Unavailable'): string {
  if (typeof value === 'string' && value.trim()) return value;
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  if (typeof value === 'boolean') return value ? 'yes' : 'no';
  return fallback;
}

export function pnlClass(value: number | null | undefined): string | undefined {
  if (typeof value !== 'number' || !Number.isFinite(value) || value === 0) return undefined;
  return value > 0 ? 'pnl-profit' : 'pnl-loss';
}

export const STRATEGY_COLORS: Record<string, string> = {
  opening_range: '#7dd3fc',
  momentum: '#f0abfc',
  vwap: '#fbbf24',
  shared: '#86efac',
};

export function strategyColor(name: string, index = 0): string {
  const fallback = ['#86efac', '#93c5fd', '#fca5a5', '#c4b5fd', '#fdba74'];
  return STRATEGY_COLORS[name] ?? fallback[index % fallback.length];
}
