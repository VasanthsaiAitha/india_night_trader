type ReportEvent = { at: string; kind: string; symbol: string; detail: string };

export type StrategySignal = {
  strategy?: string;
  side?: string;
  confidence?: number;
  entry_inr?: number | null;
  stop_inr?: number | null;
  target_inr?: number | null;
  reason?: string;
  as_of?: string;
};

export type StrategyCandidate = {
  symbol: string;
  token?: string;
  rank?: number;
  score?: number;
  price_inr?: number | null;
  selection_reason?: string;
  rejection_reason?: string | null;
  failures?: string[];
  candle_count?: number;
  expected_bars?: number;
  missing_bars?: number;
  unresolved_missing_bars?: number;
  signals?: StrategySignal[];
};

export type StrategyScan = {
  as_of?: string;
  data_source?: string;
  universe_size?: number;
  screened_count?: number;
  shortlist_size?: number;
  candidate_limit?: number;
  evaluated_count?: number;
  rejected_count?: number;
  candidates?: StrategyCandidate[];
  rejected_by_reason?: Record<string, number>;
  rejected_sample?: { symbol?: string; reason?: string }[];
  rejected_truncated?: number;
};

export type StrategyPerformance = {
  total_trades?: number;
  winning_trades?: number;
  losing_trades?: number;
  win_rate?: number;
  gross_pnl_inr?: number;
  fees_inr?: number;
  net_pnl_inr?: number;
  average_win_inr?: number;
  average_loss_inr?: number;
  profit_factor?: number | null;
  by_strategy?: Record<string, StrategyPerformance>;
  exit_reasons?: Record<string, number>;
  open_positions?: number;
  fees_paid_inr?: number;
  realized_pnl_inr?: number;
};

export type StrategyReport = {
  as_of?: string;
  signal_date?: string;
  session_date?: string;
  strategies?: string[];
  scan?: StrategyScan | null;
  scan_error?: string | null;
  performance?: StrategyPerformance | null;
  rejections?: string[];
};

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
  strategy?: StrategyReport;
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

export function isPaperReport(value: unknown): value is Report {
  if (!isRecord(value) || value.mode !== 'PAPER ONLY' ||
      (value.data_label !== 'synthetic' && value.data_label !== 'external') ||
      !Number.isSafeInteger(value.equity) || !Number.isSafeInteger(value.starting_cash)) {
    return false;
  }
  const { state, fills, events, strategy } = value;
  if (events !== undefined && (!Array.isArray(events) || !events.every(event =>
    isRecord(event) && typeof event.at === 'string' && Number.isFinite(Date.parse(event.at)) &&
    typeof event.kind === 'string' && typeof event.symbol === 'string' && typeof event.detail === 'string'
  ))) {
    return false;
  }
  if (strategy !== undefined) {
    if (!isRecord(strategy) ||
        (strategy.scan !== undefined && strategy.scan !== null && !isRecord(strategy.scan)) ||
        (strategy.performance !== undefined && strategy.performance !== null && !isRecord(strategy.performance)) ||
        (strategy.rejections !== undefined &&
          (!Array.isArray(strategy.rejections) || !strategy.rejections.every(item => typeof item === 'string'))) ||
        (strategy.strategies !== undefined &&
          (!Array.isArray(strategy.strategies) || !strategy.strategies.every(item => typeof item === 'string')))) {
      return false;
    }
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
