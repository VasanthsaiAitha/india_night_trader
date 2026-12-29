"""Typed API models for Strategy Research endpoints.

Response models are permissive about extra keys so future research fields can be
added without breaking clients, while request models forbid unknown fields.
All models describe PAPER research records only; none can submit broker orders.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

EVIDENCE_DIRECTIONS = Literal["BUY", "SELL", "HOLD"]


class PortfolioOverrideRequest(BaseModel):
    """Optional per-strategy overrides for an independent PAPER portfolio."""

    model_config = ConfigDict(extra="forbid")

    starting_capital_inr: Optional[float] = Field(
        default=None, gt=0, le=1_000_000_000, allow_inf_nan=False
    )
    max_position_inr: Optional[float] = Field(
        default=None, gt=0, le=1_000_000_000, allow_inf_nan=False
    )
    risk_per_entry_inr: Optional[float] = Field(
        default=None, gt=0, le=1_000_000_000, allow_inf_nan=False
    )
    daily_loss_inr: Optional[float] = Field(
        default=None, gt=0, le=1_000_000_000, allow_inf_nan=False
    )
    max_entries_per_day: Optional[int] = Field(default=None, ge=1, le=100)
    max_concurrent_positions: Optional[int] = Field(default=None, ge=1, le=100)

    @field_validator(
        "starting_capital_inr",
        "max_position_inr",
        "risk_per_entry_inr",
        "daily_loss_inr",
        mode="before",
    )
    @classmethod
    def reject_bool_money(cls, value):
        if isinstance(value, bool):
            raise ValueError("Monetary overrides must be positive INR numbers.")
        return value


class StrategyConfigUpdateRequest(BaseModel):
    """Request to update only the strategy block of the saved PAPER setup."""

    model_config = ConfigDict(extra="forbid")

    enabled: Optional[bool] = None
    strategies: Optional[list[str]] = Field(default=None, min_length=1, max_length=12)
    evaluation_mode: Optional[Literal["shared", "independent"]] = None
    signal_mode: Optional[Literal["historical", "live"]] = None
    max_concurrent_positions: Optional[int] = Field(default=None, ge=1, le=100)
    live_symbols: Optional[list[str]] = Field(default=None, max_length=20)
    portfolios: Optional[dict[str, PortfolioOverrideRequest]] = None


class ReportExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: Optional[str] = Field(default=None, min_length=1, max_length=160)
    include_report: bool = False


class PortfolioSettingsModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    strategy: str
    starting_capital_inr: float
    max_position_inr: float
    risk_per_entry_inr: float
    daily_loss_inr: float
    max_entries_per_day: int
    max_concurrent_positions: int
    source: Optional[str] = None


class ResearchConfigResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool
    saved: bool
    source: str
    evaluation_mode: str
    default_evaluation_mode: str
    available_evaluation_modes: list[str]
    signal_mode: str
    strategies: list[str]
    max_concurrent_positions: int
    live_symbols: list[str]
    portfolios: dict[str, PortfolioSettingsModel]
    portfolio_overrides: dict[str, dict[str, Any]]
    defaults: dict[str, float | int]
    portfolios_active: bool
    paper_only: bool
    live_auto_enabled: bool
    disclosures: list[str]


class PortfolioMonitorRecord(BaseModel):
    model_config = ConfigDict(extra="allow")

    strategy: str
    portfolio: str
    session_id: Optional[str] = None
    source: str = "journal"
    live: bool = False
    settings: dict[str, Any] = Field(default_factory=dict)
    starting_capital_paise: Optional[int] = None
    starting_capital_inr: Optional[float] = None
    cash_paise: Optional[int] = None
    cash_inr: Optional[float] = None
    equity_paise: Optional[int] = None
    equity_inr: Optional[float] = None
    realized_pnl_paise: Optional[int] = None
    realized_pnl_inr: Optional[float] = None
    unrealized_pnl_paise: Optional[int] = None
    unrealized_pnl_inr: Optional[float] = None
    fees_paid_paise: Optional[int] = None
    fees_paid_inr: Optional[float] = None
    peak_equity_paise: Optional[int] = None
    max_drawdown_paise: Optional[int] = None
    open_positions: Optional[int] = None
    closed_trades: Optional[int] = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    status: dict[str, Any] = Field(default_factory=dict)
    engine: dict[str, Any] = Field(default_factory=dict)
    performance: dict[str, Any] = Field(default_factory=dict)
    updated_at: Optional[str] = None


class ResearchStatusResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool
    state: str
    paused: bool
    error: Optional[str] = None
    evaluation_mode: str
    signal_mode: str
    session_id: Optional[str] = None
    strategies: list[str]
    live: bool = False
    outcome: dict[str, Any] = Field(default_factory=dict)
    scan: Optional[dict[str, Any]] = None
    scan_error: Optional[str] = None
    quote_source: Optional[str] = None
    data_source: Optional[str] = None
    rejections_count: int = 0
    portfolios: list[PortfolioMonitorRecord]
    latest_session_id: Optional[str] = None
    journal_session_count: int = 0
    accounting_note: Optional[str] = None
    disclosures: list[str] = Field(default_factory=list)


class PerformanceMetrics(BaseModel):
    model_config = ConfigDict(extra="allow")

    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    breakeven_trades: int = 0
    win_rate: Optional[float] = None
    gross_pnl_inr: float = 0.0
    fees_inr: float = 0.0
    net_pnl_inr: float = 0.0
    gross_pnl_paise: Optional[int] = None
    fees_paise: Optional[int] = None
    net_pnl_paise: Optional[int] = None
    average_win_inr: Optional[float] = None
    average_loss_inr: Optional[float] = None
    profit_factor: Optional[float] = None
    expectancy_inr: Optional[float] = None
    average_holding_seconds: Optional[float] = None
    average_realized_r: Optional[float] = None
    max_consecutive_wins: Optional[int] = None
    max_consecutive_losses: Optional[int] = None
    capital_utilization_pct: Optional[float] = None
    daily_loss_limit_utilization_pct: Optional[float] = None
    return_pct: Optional[float] = None
    max_drawdown_inr: Optional[float] = None
    max_drawdown_pct: Optional[float] = None
    exit_reasons: dict[str, int] = Field(default_factory=dict)
    open_positions: int = 0
    starting_capital_inr: Optional[float] = None
    fees_paid_inr: Optional[float] = None
    realized_pnl_inr: Optional[float] = None
    unrealized_pnl_inr: Optional[float] = None
    insufficient_evidence: bool = True
    evidence_level: Optional[str] = None
    unavailable_metrics: dict[str, str] = Field(default_factory=dict)
    formulas: dict[str, str] = Field(default_factory=dict)
    accounting: Optional[str] = None


class ComparisonRow(BaseModel):
    model_config = ConfigDict(extra="allow")

    strategy: str
    eligible: bool
    insufficient_evidence: bool
    evidence_reasons: list[str] = Field(default_factory=list)
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: Optional[float] = None
    gross_pnl_inr: Optional[float] = None
    fees_inr: Optional[float] = None
    net_pnl_inr: Optional[float] = None
    profit_factor: Optional[float] = None
    expectancy_inr: Optional[float] = None
    return_pct: Optional[float] = None
    max_drawdown_inr: Optional[float] = None
    open_positions: int = 0


class ComparisonResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: Optional[str] = None
    comparison_status: str
    comparison_note: str
    insufficient_portfolios: list[str] = Field(default_factory=list)
    min_trades_for_evidence: int = 1
    portfolios: list[ComparisonRow] = Field(default_factory=list)
    ranking: list[str] = Field(default_factory=list)
    ranking_withheld: bool = True
    promotion: str = "research_only_not_promoted"
    auto_promoted: bool = False
    disclosures: list[str] = Field(default_factory=list)


class PortfolioRecord(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: str
    strategy: str
    portfolio: str
    starting_capital_paise: int
    starting_capital_inr: float
    cash_paise: int
    cash_inr: float
    realized_pnl_paise: int
    realized_pnl_inr: float
    fees_paid_paise: int
    fees_paid_inr: float
    equity_paise: int
    equity_inr: float
    peak_equity_paise: int
    max_drawdown_paise: int
    unrealized_pnl_paise: Optional[int] = None
    open_positions: int
    closed_trades: int
    settings: dict[str, Any] = Field(default_factory=dict)
    engine: dict[str, Any] = Field(default_factory=dict)
    performance: dict[str, Any] = Field(default_factory=dict)
    analytics: dict[str, Any] = Field(default_factory=dict)
    updated_at: str
    metrics: Optional[PerformanceMetrics] = None


class EquityPoint(BaseModel):
    model_config = ConfigDict(extra="allow")

    at: str
    equity_paise: int
    equity_inr: float


class EquityHistoryResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: Optional[str] = None
    portfolios: dict[str, list[EquityPoint]] = Field(default_factory=dict)


class MetricsResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: Optional[str] = None
    metrics: dict[str, PerformanceMetrics] = Field(default_factory=dict)
    comparison: ComparisonResponse
    accounting: str = "decimal_paise"
    notes: list[str] = Field(default_factory=list)


class TradeRecord(BaseModel):
    model_config = ConfigDict(extra="allow")

    trade_key: str
    session_id: str
    portfolio: str
    strategy: str
    symbol: str
    token: Optional[str] = None
    side: str = "BUY"
    quantity: int
    entry_price_paise: int
    exit_price_paise: int
    entry_date: Optional[str] = None
    exit_date: Optional[str] = None
    entry_fee_paise: int = 0
    exit_fee_paise: int = 0
    gross_pnl_paise: int = 0
    net_pnl_paise: int = 0
    exit_reason: Optional[str] = None
    signal_confidence: Optional[float] = None
    entry_at: Optional[str] = None
    exit_at: Optional[str] = None
    planned_risk_paise: Optional[int] = None
    net_pnl_inr: Optional[float] = None
    gross_pnl_inr: Optional[float] = None
    fees_inr: Optional[float] = None
    entry_price_inr: Optional[float] = None
    exit_price_inr: Optional[float] = None


class TradeListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: Optional[str] = None
    count: int = 0
    trades: list[TradeRecord] = Field(default_factory=list)


class FillRecord(BaseModel):
    model_config = ConfigDict(extra="allow")

    fill_key: str
    session_id: str
    portfolio: str
    strategy: str
    symbol: str
    side: str
    quantity: int
    price_paise: int
    fee_paise: int = 0
    pnl_paise: int = 0
    at: str
    reason: Optional[str] = None
    exit_reason: Optional[str] = None


class SignalRecord(BaseModel):
    model_config = ConfigDict(extra="allow")

    signal_key: str
    session_id: str
    strategy: str
    symbol: str
    token: Optional[str] = None
    side: str = "HOLD"
    confidence: Optional[float] = None
    entry_paise: Optional[int] = None
    stop_paise: Optional[int] = None
    target_paise: Optional[int] = None
    reason: Optional[str] = None
    as_of: Optional[str] = None
    observed_at: Optional[str] = None
    data_source: Optional[str] = None
    selection_rank: Optional[int] = None
    selection_score: Optional[float] = None


class SignalListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: Optional[str] = None
    count: int = 0
    signals: list[SignalRecord] = Field(default_factory=list)


class RejectionRecord(BaseModel):
    model_config = ConfigDict(extra="allow")

    rejection_key: str
    session_id: str
    strategy: Optional[str] = None
    symbol: Optional[str] = None
    category: str
    reason: str
    recorded_at: Optional[str] = None


class RejectionReasonCount(BaseModel):
    reason: str
    count: int


class RejectionAnalysisResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: Optional[str] = None
    total: int = 0
    by_category: dict[str, int] = Field(default_factory=dict)
    by_strategy: dict[str, int] = Field(default_factory=dict)
    top_reasons: list[RejectionReasonCount] = Field(default_factory=list)
    rejections: list[RejectionRecord] = Field(default_factory=list)
    disclosures: list[str] = Field(default_factory=list)


class TradeExplanationResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: str
    trade_key: str
    trade: TradeRecord
    portfolio: PortfolioRecord
    metrics: PerformanceMetrics
    signal: Optional[SignalRecord] = None
    signals: list[SignalRecord] = Field(default_factory=list)
    fills: list[FillRecord] = Field(default_factory=list)
    related_rejections: list[RejectionRecord] = Field(default_factory=list)
    portfolio_settings: dict[str, Any] = Field(default_factory=dict)
    accounting: dict[str, Any] = Field(default_factory=dict)
    entry_explanation: str
    exit_explanation: str
    provenance: dict[str, Any] = Field(default_factory=dict)
    metrics_snapshot: dict[str, Any] = Field(default_factory=dict)
    disclosures: list[str] = Field(default_factory=list)
    investment_advice: bool = False


class PortfolioListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: Optional[str] = None
    count: int = 0
    portfolios: list[PortfolioRecord] = Field(default_factory=list)


class PortfolioDetailResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: str
    portfolio: PortfolioRecord
    metrics: PerformanceMetrics
    comparison_row: Optional[ComparisonRow] = None
    trades: list[TradeRecord] = Field(default_factory=list)
    fills: list[FillRecord] = Field(default_factory=list)
    equity: list[EquityPoint] = Field(default_factory=list)
    disclosures: list[str] = Field(default_factory=list)


class SessionSummary(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: str
    recorded_at: str
    first_recorded_at: str
    report_sha256: str
    source: str
    classification: str
    data_label: Optional[str] = None
    evaluation_mode: Optional[str] = None
    signal_mode: Optional[str] = None
    session_date: Optional[str] = None
    signal_date: Optional[str] = None
    outcome_status: Optional[str] = None
    outcome_detail: Optional[str] = None
    completion_status: str
    is_complete: bool
    is_incomplete: bool
    is_synthetic: bool
    is_live_paper: bool
    config_hash: Optional[str] = None
    strategies: list[str] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)


class SessionListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    count: int = 0
    sessions: list[SessionSummary] = Field(default_factory=list)
    filters: dict[str, Any] = Field(default_factory=dict)


class SessionDetailResponse(SessionSummary):
    model_config = ConfigDict(extra="allow")

    portfolios: list[PortfolioRecord] = Field(default_factory=list)
    equity: EquityHistoryResponse
    market_data: dict[str, Any] = Field(default_factory=dict)
    rejections_summary: dict[str, Any] = Field(default_factory=dict)
    report: Optional[dict[str, Any]] = None


class SymbolHealth(BaseModel):
    model_config = ConfigDict(extra="allow")

    symbol: str
    source: Optional[str] = None
    observed_at: Optional[str] = None
    bar_count: Optional[int] = None
    first_bar_at: Optional[str] = None
    last_bar_at: Optional[str] = None
    skipped_rows: Optional[int] = None
    rejected_provider_bars: Optional[int] = None
    cache_written: bool = False
    holdout_touched: bool = False
    rejection_reason: Optional[str] = None
    error: Optional[str] = None


class MarketDataCounts(BaseModel):
    model_config = ConfigDict(extra="allow")

    symbols: int = 0
    with_bars: int = 0
    with_errors: int = 0
    cache_written: bool = False
    holdout_touched: bool = False


class MarketDataHealthResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: Optional[str] = None
    signal_mode: Optional[str] = None
    evaluation_mode: Optional[str] = None
    data_source: Optional[str] = None
    quote_source: Optional[str] = None
    scan_error: Optional[str] = None
    symbols: list[SymbolHealth] = Field(default_factory=list)
    counts: MarketDataCounts = Field(default_factory=MarketDataCounts)
    disclosures: list[str] = Field(default_factory=list)


class ExportRecord(BaseModel):
    model_config = ConfigDict(extra="allow")

    export_id: str
    session_id: str
    generated_at: str
    session_date: Optional[str] = None
    classification: Optional[str] = None
    completion_status: Optional[str] = None
    report_sha256: str
    json_path: str
    csv_path: str
    html_path: str
    sections: int
    formats: str


class ExportListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    count: int = 0
    exports: list[ExportRecord] = Field(default_factory=list)


class ExportSectionSummary(BaseModel):
    model_config = ConfigDict(extra="allow")

    order: int
    section_id: str
    title: str
    status: str
    summary: str


class ExportResultResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    export: ExportRecord
    section_count: int
    sections: list[ExportSectionSummary] = Field(default_factory=list)
    downloads: dict[str, str] = Field(default_factory=dict)
    morning_report: Optional[dict[str, Any]] = None
