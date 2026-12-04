type ReportEvent = { at: string; kind: string; symbol: string; detail: string };

export type Report = {
  events?: ReportEvent[];
  mode: 'PAPER ONLY';
  data_label: 'synthetic' | 'external';
  equity: number;
  starting_cash: number;
  state: {
    last_at: string | null;
    last_health: string;
    session_outcome?: { status: 'running' | 'complete' | 'incomplete'; detail: string };
    positions: Record<string, { qty: number; cost: number }>;
  };
  fills: { symbol: string; side: 'BUY' | 'SELL'; qty: number; price: number }[];
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

export function isPaperReport(value: unknown): value is Report {
  if (!isRecord(value) || value.mode !== 'PAPER ONLY' ||
      (value.data_label !== 'synthetic' && value.data_label !== 'external') ||
      !Number.isSafeInteger(value.equity) || !Number.isSafeInteger(value.starting_cash)) {
    return false;
  }
  const { state, fills, events } = value;
  if (events !== undefined && (!Array.isArray(events) || !events.every(event =>
    isRecord(event) && typeof event.at === 'string' && Number.isFinite(Date.parse(event.at)) &&
    typeof event.kind === 'string' && typeof event.symbol === 'string' && typeof event.detail === 'string'
  ))) {
    return false;
  }
  if (!isRecord(state) || typeof state.last_health !== 'string' || !isRecord(state.positions)) {
    return false;
  }
  const outcome = state.session_outcome;
  if (outcome !== undefined && (!isRecord(outcome) || typeof outcome.detail !== 'string' ||
      (outcome.status !== 'running' && outcome.status !== 'complete' && outcome.status !== 'incomplete'))) {
    return false;
  }
  const { last_at: lastAt } = state;
  if (lastAt !== null && (typeof lastAt !== 'string' || !Number.isFinite(Date.parse(lastAt)))) {
    return false;
  }
  return Object.values(state.positions).every(position =>
    isRecord(position) && Number.isSafeInteger(position.qty) && Number.isSafeInteger(position.cost)
  ) && Array.isArray(fills) && fills.every(fill =>
    isRecord(fill) && typeof fill.symbol === 'string' && (fill.side === 'BUY' || fill.side === 'SELL') &&
    Number.isSafeInteger(fill.qty) && Number.isSafeInteger(fill.price)
  );
}
