"""Dynamic scanner integration for market and sector intelligence (Phase 5).

Research-only shadow engine. Runs the existing dynamic scanner in four
independent research modes and compares them:

A. Existing baseline ranking            - no market or sector evidence
B. Market intelligence only             - market_evidence supplied
C. Sector intelligence only             - sector_map + sector_performance supplied
D. Combined market and sector intelligence - both supplied

Shows promotions, displacements, ranking changes, missing evidence and
rejection reasons. Original trading decisions are preserved: this module only
runs the scanner and reports comparisons; it never touches the baseline
PAPER session, trades, positions, risk limits or orders.

Disabled by default: nothing runs unless an explicit caller invokes the engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Mapping, Optional

from backend.core.market_time import current_trading_date
from backend.analytics.intelligence_common import dated_candles
from backend.market_data.dynamic_scan import (
    DynamicScanner,
)
MODE_BASELINE = "baseline"
MODE_MARKET = "market_only"
MODE_SECTOR = "sector_only"
MODE_COMBINED = "combined"
MODES = (MODE_BASELINE, MODE_MARKET, MODE_SECTOR, MODE_COMBINED)

NO_SUITABLE_STRATEGY = "NO SUITABLE STRATEGY"


@dataclass
class ModeResult:
    """Outcome of one research mode."""

    mode: str
    available: bool
    selected: list[dict]           # ranked selected candidates
    rejected: list[dict]           # rejected candidates
    selected_symbols: list[str]
    rejected_count: int
    no_suitable_stocks: bool
    missing_information: dict      # symbol -> missing reasons
    rejection_reasons: dict        # symbol -> reason
    coverage: dict
    market_direction: Optional[dict]
    sector_strength: Optional[dict]
    error: Optional[str] = None


@dataclass
class MarketSectorScannerResult:
    """Complete four-mode comparison output."""

    as_of: date
    generated_at: str
    budget_inr: Decimal
    modes: dict                      # mode -> ModeResult dict
    comparisons: dict                # pairwise mode comparisons
    promotions: list[dict]           # selected in a mode but not baseline
    displacements: list[dict]        # selected in baseline but not in a mode
    ranking_changes: list[dict]      # symbol -> rank changes across modes
    missing_evidence_summary: dict   # mode -> missing evidence
    disclosures: list[str]


class MarketSectorScanner:
    """Runs the dynamic scanner in four research modes and compares them."""

    def __init__(self, *,
                 config: Optional[Mapping[str, object]] = None,
                 now: Optional[datetime] = None):
        self.cfg = dict(config) if config else {}
        self.now = now or datetime.now(timezone.utc)
        if self.now.tzinfo is None:
            self.now = self.now.replace(tzinfo=timezone.utc)

    # --------------------------------------------------------------- entry point
    def compare(self, *,
                instruments: Mapping[str, dict],
                budget_inr,
                daily_provider=None,
                intraday_provider=None,
                quote_provider=None,
                coverage_provider=None,
                market_evidence: Optional[Mapping[str, object]] = None,
                sector_map: Optional[Mapping[str, str]] = None,
                sector_performance: Optional[Mapping[str, Mapping[str, object]]] = None,
                as_of: Optional[date] = None) -> MarketSectorScannerResult:
        """Run all four modes and compare.

        Mode A (baseline) runs with no market/sector evidence.
        Mode B runs with market_evidence only.
        Mode C runs with sector_map/sector_performance only.
        Mode D runs with both.
        """
        as_of = as_of or current_trading_date()
        budget = Decimal(str(budget_inr))

        # Reuse the same observations across the four counterfactual scans.
        if daily_provider is not None:
            read_daily = daily_provider
            daily_provider = lru_cache(maxsize=None)(
                lambda token: dated_candles(read_daily(token) or (), as_of))
        if intraday_provider is not None:
            intraday_provider = lru_cache(maxsize=None)(intraday_provider)
        if quote_provider is not None:
            quote_provider = lru_cache(maxsize=None)(quote_provider)
        if coverage_provider is not None:
            coverage_provider = lru_cache(maxsize=None)(coverage_provider)

        results: dict[str, ModeResult] = {}

        # Mode A: baseline (no evidence).
        results[MODE_BASELINE] = self._run_mode(
            MODE_BASELINE, instruments, budget, daily_provider, intraday_provider,
            quote_provider, coverage_provider,
            market_evidence=None, sector_map=None, sector_performance=None, as_of=as_of)

        # Mode B: market intelligence only.
        results[MODE_MARKET] = self._run_mode(
            MODE_MARKET, instruments, budget, daily_provider, intraday_provider,
            quote_provider, coverage_provider,
            market_evidence=market_evidence, sector_map=None, sector_performance=None, as_of=as_of)

        # Mode C: sector intelligence only.
        results[MODE_SECTOR] = self._run_mode(
            MODE_SECTOR, instruments, budget, daily_provider, intraday_provider,
            quote_provider, coverage_provider,
            market_evidence=None, sector_map=sector_map, sector_performance=sector_performance, as_of=as_of)

        # Mode D: combined.
        results[MODE_COMBINED] = self._run_mode(
            MODE_COMBINED, instruments, budget, daily_provider, intraday_provider,
            quote_provider, coverage_provider,
            market_evidence=market_evidence, sector_map=sector_map, sector_performance=sector_performance, as_of=as_of)

        baseline = results[MODE_BASELINE]
        comparisons = self._compare_modes(results)
        promotions, displacements, ranking_changes = self._deltas(results)
        missing_summary = {mode: self._missing_summary(r)
                           for mode, r in results.items()}

        return MarketSectorScannerResult(
            as_of=as_of,
            generated_at=self.now.astimezone(timezone.utc).isoformat(),
            budget_inr=budget,
            modes={mode: self._mode_to_dict(r) for mode, r in results.items()},
            comparisons=comparisons,
            promotions=promotions,
            displacements=displacements,
            ranking_changes=ranking_changes,
            missing_evidence_summary=missing_summary,
            disclosures=self._disclosures(),
        )

    # --------------------------------------------------------------- single mode
    def _run_mode(self, mode: str, instruments, budget, daily_provider,
                  intraday_provider, quote_provider, coverage_provider,
                  market_evidence, sector_map, sector_performance, as_of):
        try:
            scanner = DynamicScanner(
                instruments,
                config={**self.cfg, "reserve_missing_sector_weight": bool(sector_performance)},
                daily_candles=daily_provider,
                intraday_candles=intraday_provider,
                quotes=quote_provider,
                coverage=coverage_provider,
                market_evidence=market_evidence,
                sector_map=sector_map,
                sector_performance=sector_performance,
                as_of=as_of,
                now=self.now,
            )
            report = scanner.scan(budget)
        except Exception:  # noqa: BLE001 â€” one mode must not break others
            return ModeResult(
                mode=mode, available=False, selected=[], rejected=[],
                selected_symbols=[], rejected_count=0, no_suitable_stocks=True,
                missing_information={}, rejection_reasons={}, coverage={},
                market_direction=None, sector_strength=None,
                error="Research scan could not be completed.",
            )

        selected = [item for item in report.selected]
        rejected = [item for item in report.rejected]

        missing_info = {}
        rejection_reasons = {}
        for item in selected + rejected:
            if item.missing_information:
                missing_info[item.symbol] = list(item.missing_information)
            if item.rejection_reason:
                rejection_reasons[item.symbol] = item.rejection_reason

        return ModeResult(
            mode=mode, available=True,
            selected=[item.to_dict() for item in selected],
            rejected=[item.to_dict() for item in rejected],
            selected_symbols=[item.symbol for item in selected],
            rejected_count=len(rejected),
            no_suitable_stocks=report.no_suitable_stocks,
            missing_information=missing_info,
            rejection_reasons=rejection_reasons,
            coverage=report.coverage_report,
            market_direction=report.market_direction,
            sector_strength=report.sector_strength,
        )

    # --------------------------------------------------------------- comparisons
    def _compare_modes(self, results: Mapping[str, ModeResult]) -> dict:
        baseline = results[MODE_BASELINE]
        baseline_set = set(baseline.selected_symbols)
        out = {}
        for mode in (MODE_MARKET, MODE_SECTOR, MODE_COMBINED):
            r = results[mode]
            mode_set = set(r.selected_symbols)
            out[mode] = {
                "available": r.available,
                "selected_count": len(r.selected_symbols),
                "baseline_selected_count": len(baseline.selected_symbols),
                "added": sorted(mode_set - baseline_set),
                "removed": sorted(baseline_set - mode_set),
                "retained": sorted(baseline_set & mode_set),
                "no_suitable_stocks": r.no_suitable_stocks,
                "baseline_no_suitable": baseline.no_suitable_stocks,
                "rank_changes": self._rank_changes(baseline, r),
            }
        return out

    @staticmethod
    def _rank_changes(baseline: ModeResult, other: ModeResult) -> list[dict]:
        base_rank = {item["symbol"]: item.get("rank")
                     for item in baseline.selected}
        other_rank = {item["symbol"]: item.get("rank")
                      for item in other.selected}
        changes = []
        for symbol in sorted(set(base_rank) & set(other_rank)):
            br = base_rank[symbol]
            or_ = other_rank[symbol]
            if br != or_:
                changes.append({
                    "symbol": symbol,
                    "baseline_rank": br,
                    "mode_rank": or_,
                    "change": (or_ - br) if (br is not None and or_ is not None) else None,
                })
        return changes

    def _deltas(self, results: Mapping[str, ModeResult]):
        baseline = results[MODE_BASELINE]
        baseline_set = set(baseline.selected_symbols)
        promotions = []
        displacements = []
        ranking_changes = []

        for mode in (MODE_MARKET, MODE_SECTOR, MODE_COMBINED):
            r = results[mode]
            if not baseline.available or not r.available:
                continue
            mode_set = set(r.selected_symbols)
            for symbol in sorted(mode_set - baseline_set):
                promotions.append({
                    "symbol": symbol,
                    "mode": mode,
                    "rank": next((i["rank"] for i in r.selected if i["symbol"] == symbol), None),
                    "reason": "Selected with intelligence evidence; not in baseline.",
                })
            for symbol in sorted(baseline_set - mode_set):
                displacements.append({
                    "symbol": symbol,
                    "mode": mode,
                    "baseline_rank": next((i["rank"] for i in baseline.selected if i["symbol"] == symbol), None),
                    "reason": "Dropped when intelligence evidence applied; was in baseline.",
                })
            ranking_changes.extend(self._rank_changes(baseline, r))

        return promotions, displacements, ranking_changes

    @staticmethod
    def _missing_summary(result: ModeResult) -> dict:
        total = len(result.missing_information)
        symbols_missing = sorted(result.missing_information.keys())
        return {
            "symbols_with_missing_information": total,
            "symbols": symbols_missing,
            "rejection_reasons": dict(result.rejection_reasons),
            "no_suitable_stocks": result.no_suitable_stocks,
        }

    def _mode_to_dict(self, r: ModeResult) -> dict:
        return {
            "mode": r.mode,
            "available": r.available,
            "selected_count": len(r.selected_symbols),
            "selected_symbols": r.selected_symbols,
            "rejected_count": r.rejected_count,
            "no_suitable_stocks": r.no_suitable_stocks,
            "error": r.error,
            "market_direction": r.market_direction,
            "sector_strength": r.sector_strength,
            "coverage": r.coverage,
            "selected": r.selected,
        }

    def _disclosures(self) -> list[str]:
        return [
            "Market-sector scanner comparison is PAPER research only. No orders are placed and no broker is contacted.",
            "The four modes are independent research hypotheses; none changes the baseline PAPER session, trades, positions, risk limits or orders.",
            "Scores are ranking indices, not probabilities of profit. NO SUITABLE STOCKS is a valid outcome.",
            "Missing evidence is reported per mode and per symbol; nothing is fabricated.",
            "Original trading decisions are preserved: this is a shadow comparison only.",
        ]
