"""Deterministic sector intelligence for Indian cash equities (Phase 2).

Research-only shadow engine. Calculates sector momentum, relative performance
against NIFTY, breadth, volatility and sector rankings from dated sector
membership and cached candles. Distinguishes official sector indices
(NIFTY BANK, NIFTY IT, ...) from calculated equal-weighted proxies and never
fabricates unavailable data.

Disabled by default: nothing runs unless an explicit caller invokes the engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Mapping, Optional, Sequence

from backend.core.market_time import IST, NSE_CALENDAR, current_trading_date
from backend.market_data.cache import Candle
from backend.analytics.intelligence_common import (
    CALCULATED,
    OFFICIAL,
    advance_decline, dated_candles, aligned_momentum,
    clamp,
    rate_of_change,
    returns_list,
    volatility_band,
    volatility_of_returns,
)

# The ten supported sectors.
SECTORS = (
    "Banking",
    "IT",
    "Pharmaceuticals",
    "Automobile",
    "FMCG",
    "Metals",
    "Energy",
    "Infrastructure",
    "Realty",
    "Financial services",
)

# Official NSE sector index symbols (when present in the cached master).
OFFICIAL_SECTOR_INDICES = {
    "Banking": "NIFTY BANK",
    "IT": "NIFTY IT",
    "Pharmaceuticals": "NIFTY PHARMA",
    "Automobile": "NIFTY AUTO",
    "FMCG": "NIFTY FMCG",
    "Metals": "NIFTY METAL",
    "Energy": "NIFTY ENERGY",
    "Infrastructure": "NIFTY INFRA",
    "Realty": "NIFTY REALTY",
    "Financial services": "NIFTY FIN SERV",
}

DEFAULT_CONFIG = {
    # Maximum trading sessions between last sector/index candle and as_of.
    "max_daily_session_age": 3,
    # Minimum candles required before sector momentum is reported.
    "min_index_candles": 21,
    # Minimum member stocks required for a calculated proxy.
    "min_proxy_members": 5,
    # Minimum distinct stocks required to report sector breadth.
    "min_breadth_symbols": 5,
    # Momentum / volatility windows (days).
    "momentum_window": 5,
    "volatility_window": 20,
    # Volatility bands (daily standard deviation of returns).
    "vol_low_max": 0.010,
    "vol_normal_max": 0.020,
    "vol_elevated_max": 0.030,
    "vol_high_max": 0.050,
}


@dataclass
class SectorMembership:
    """Dated membership of one symbol in one sector."""

    symbol: str
    sector: str
    effective_from: date
    effective_through: Optional[date] = None

    def covers(self, as_of: date) -> bool:
        if as_of < self.effective_from:
            return False
        if self.effective_through is not None and as_of > self.effective_through:
            return False
        return True


@dataclass
class SectorCondition:
    """Condition of one sector."""

    sector: str
    available: bool
    source: str                      # official | calculated | missing
    index_symbol: Optional[str]      # official index symbol or None
    is_proxy: bool                   # True when derived from member stocks
    close_inr: Optional[float] = None
    momentum_pct: Optional[float] = None
    momentum_score: Optional[float] = None
    volatility: Optional[float] = None
    volatility_class: str = "Insufficient evidence"
    candle_count: int = 0
    last_date: Optional[date] = None
    session_age: Optional[int] = None
    fresh: bool = False
    member_count: int = 0
    members_with_evidence: int = 0
    note: str = ""


@dataclass
class SectorBreadth:
    """Breadth within one sector."""

    advances: int = 0
    declines: int = 0
    unchanged: int = 0
    ratio: Optional[float] = None
    ratio_score: Optional[float] = None
    symbol_count: int = 0
    available: bool = False
    note: str = ""


@dataclass
class SectorIntelligenceResult:
    """Complete Phase 2 sector intelligence output."""

    as_of: date
    generated_at: str
    sectors: dict                      # sector -> SectorCondition dict
    rankings: list[dict]               # strongest -> weakest
    relative_to_nifty: dict            # sector -> relative performance vs NIFTY
    breadth: dict                      # sector -> SectorBreadth dict
    nifty: Optional[dict]
    missing_evidence: list[str]
    disclosures: list[str]


class SectorIntelligenceEngine:
    """Evaluates sector performance deterministically from dated membership."""

    def __init__(self, *,
                 config: Optional[Mapping[str, object]] = None,
                 now: Optional[datetime] = None):
        self.cfg = dict(DEFAULT_CONFIG)
        if config:
            self.cfg.update(config)
        self.now = now or datetime.now(timezone.utc)
        if self.now.tzinfo is None:
            self.now = self.now.replace(tzinfo=timezone.utc)

    # --------------------------------------------------------------- entry point
    def evaluate(self, *,
                 sector_membership: Mapping[str, Sequence[SectorMembership]],
                 sector_index_candles: Mapping[str, Sequence[Candle]],
                 stock_candles: Mapping[str, Sequence[Candle]],
                 nifty_candles: Sequence[Candle],
                 as_of: Optional[date] = None) -> SectorIntelligenceResult:
        """Run the full sector intelligence evaluation.

        ``sector_membership`` maps a sector name to its dated membership rows.
        Only memberships covering ``as_of`` are used (dated membership, no
        look-ahead). ``sector_index_candles`` holds official sector index
        candles keyed by index symbol. ``stock_candles`` holds member stock
        candles. ``nifty_candles`` is used for relative performance.
        """
        as_of = as_of or current_trading_date()

        nifty = self._index_summary("NIFTY 50", list(nifty_candles), as_of)

        sector_conditions: dict[str, SectorCondition] = {}
        missing_evidence: list[str] = []

        for sector in SECTORS:
            members = self._members_at(sector_membership.get(sector, ()), as_of)
            cond, missing = self._sector_condition(
                sector, members, sector_index_candles, stock_candles, as_of,
                sector_membership.get(sector, ()))
            sector_conditions[sector] = cond
            missing_evidence.extend(missing)

        # Sector rankings by momentum score (available first).
        rankings = self._rank_sectors(sector_conditions)

        # Relative performance vs NIFTY over the momentum window.
        relative_to_nifty = self._relative_to_nifty(
            sector_conditions, nifty, as_of, sector_index_candles, nifty_candles)

        # Per-sector breadth (already dicts from _sector_breadth).
        breadth = self._sector_breadth(
            sector_membership, stock_candles, as_of)

        return SectorIntelligenceResult(
            as_of=as_of,
            generated_at=self.now.astimezone(timezone.utc).isoformat(),
            sectors={sector: self._cond_to_dict(cond)
                     for sector, cond in sector_conditions.items()},
            rankings=rankings,
            relative_to_nifty=relative_to_nifty,
            breadth=breadth,
            nifty=nifty,
            missing_evidence=missing_evidence,
            disclosures=self._disclosures(),
        )

    # --------------------------------------------------------------- membership
    @staticmethod
    def _members_at(rows: Sequence[SectorMembership], as_of: date) -> list[str]:
        """Symbols whose membership covers ``as_of`` (dated, point-in-time)."""
        symbols = []
        for row in rows:
            if row.covers(as_of):
                symbols.append(row.symbol)
        return sorted(set(symbols))

    # --------------------------------------------------------------- sector
    def _sector_condition(self, sector: str, members: list[str],
                          sector_index_candles: Mapping[str, Sequence[Candle]],
                          stock_candles: Mapping[str, Sequence[Candle]],
                          as_of: date, memberships):
        missing: list[str] = []
        index_symbol = OFFICIAL_SECTOR_INDICES.get(sector)
        official_candles = dated_candles(sector_index_candles.get(index_symbol, []), as_of) \
            if index_symbol else []

        # Prefer the official index; fall back to an equal-weighted calculated proxy.
        if official_candles:
            cond = self._index_condition(sector, index_symbol, official_candles,
                                         as_of, source=OFFICIAL, is_proxy=False)
            cond.members_with_evidence = sum(bool(dated_candles(stock_candles.get(sym, ()), as_of)) for sym in members)
        else:
            proxy_candles = self._proxy_candles(members, stock_candles, as_of, memberships)
            if proxy_candles:
                cond = self._index_condition(sector, None, proxy_candles,
                                             as_of, source=CALCULATED, is_proxy=True)
                cond.members_with_evidence = sum(bool(dated_candles(stock_candles.get(sym, ()), as_of)) for sym in members)
                missing.append(
                    f"No official index for {sector}; using equal-weighted proxy "
                    f"over {len(members)} member(s).")
            else:
                cond = SectorCondition(
                    sector=sector, available=False, source="missing",
                    index_symbol=index_symbol, is_proxy=False,
                    note="No official index candles and insufficient members for a proxy.")
                missing.append(f"No candles available for sector {sector}.")
        cond.member_count = len(members)
        return cond, missing

    def _proxy_candles(self, members: list[str],
                       stock_candles: Mapping[str, Sequence[Candle]],
                       as_of: date, memberships) -> Optional[Sequence[Candle]]:
        """Equal-weighted, rebased member series on dates with a fixed cohort."""
        histories = {}
        for symbol in members:
            rows = dated_candles(stock_candles.get(symbol, ()), as_of)
            if rows and any(row.symbol == symbol and row.covers(rows[0].trade_date)
                            and row.covers(as_of) for row in memberships):
                histories[symbol] = {bar.trade_date: bar for bar in rows}
        if len(histories) < 5:
            return None
        dates = sorted(set.intersection(*(set(history) for history in histories.values())))
        if len(dates) < int(self.cfg["min_index_candles"]):
            return None
        proxy = []
        for day in dates:
            level = round(10000 * sum(
                history[day].close / history[dates[0]].close
                for history in histories.values()) / len(histories))
            proxy.append(Candle("__PROXY__", "0", datetime.combine(day, datetime.min.time(), timezone.utc),
                                day, level, level, level, level, 0))
        return proxy

    def _index_condition(self, sector: str, index_symbol: Optional[str],
                         candles: Sequence[Candle], as_of: date,
                         source: str, is_proxy: bool) -> SectorCondition:
        max_age = int(self.cfg.get("max_daily_session_age", 3))
        min_candles = int(self.cfg.get("min_index_candles", 21))
        last_date = candles[-1].trade_date
        cond = SectorCondition(
            sector=sector, available=False, source=source,
            index_symbol=index_symbol, is_proxy=is_proxy,
            close_inr=candles[-1].close / 100.0,
            candle_count=len(candles),
            last_date=last_date,
            session_age=self._session_age(last_date, as_of),
            fresh=False,
        )
        if not self._fresh(last_date, as_of, max_age):
            cond.note = (f"Stale sector evidence: last candle "
                         f"{cond.last_date.isoformat()} is "
                         f"{cond.session_age} session(s) old (max {max_age}).")
            return cond
        if len(candles) < min_candles:
            cond.note = (f"Fewer than {min_candles} candles for {sector}.")
            return cond

        cond.fresh = True
        cond.available = True
        close_series = [c.close / 100.0 for c in candles]
        close = close_series[-1]
        cond.close_inr = close

        # Momentum.
        mom = rate_of_change(close_series, int(self.cfg.get("momentum_window", 5)))
        if mom is not None:
            cond.momentum_pct = mom
            cond.momentum_score = clamp(mom / 0.05 * 100.0, -100.0, 100.0)

        # Volatility.
        rets = returns_list(candles)
        vol = volatility_of_returns(rets, int(self.cfg.get("volatility_window", 20)))
        if vol is not None:
            cond.volatility = vol
            cond.volatility_class = volatility_band(
                vol, None,
                float(self.cfg["vol_low_max"]), float(self.cfg["vol_normal_max"]),
                float(self.cfg["vol_elevated_max"]), float(self.cfg["vol_high_max"]),
            )

        cond.note = ("Official sector index" if source == OFFICIAL
                     else "Calculated equal-weighted proxy")
        return cond

    @staticmethod
    def _session_age(last_date: date, as_of: date) -> Optional[int]:
        if last_date > as_of:
            return None
        age = 0
        day = last_date
        while day < as_of:
            day = date.fromordinal(day.toordinal() + 1)
            if NSE_CALENDAR.is_historical_trading_day(day):
                age += 1
        return age

    @staticmethod
    def _fresh(last_date: date, as_of: date, max_age: int) -> bool:
        age = SectorIntelligenceEngine._session_age(last_date, as_of)
        return age is not None and age <= max_age

    # --------------------------------------------------------------- ranking
    def _rank_sectors(self, sector_conditions: Mapping[str, SectorCondition]) -> list[dict]:
        ranked = []
        for sector, cond in sector_conditions.items():
            ranked.append({
                "sector": sector,
                "source": cond.source,
                "is_proxy": cond.is_proxy,
                "available": cond.available,
                "momentum_pct": round(cond.momentum_pct, 6) if cond.momentum_pct is not None else None,
                "momentum_score": round(cond.momentum_score, 2) if cond.momentum_score is not None else None,
                "volatility": round(cond.volatility, 6) if cond.volatility is not None else None,
                "volatility_class": cond.volatility_class,
                "close_inr": round(cond.close_inr, 4) if cond.close_inr is not None else None,
                "member_count": cond.member_count,
                "members_with_evidence": cond.members_with_evidence,
                "note": cond.note,
            })
        available = [r for r in ranked if r["available"] and r["momentum_score"] is not None]
        unavailable = [r for r in ranked if not (r["available"] and r["momentum_score"] is not None)]
        available.sort(key=lambda r: (-r["momentum_score"], r["sector"]))
        for position, r in enumerate(available, start=1):
            r["rank"] = position
        for r in unavailable:
            r["rank"] = None
        return available + unavailable

    # --------------------------------------------------------------- relative
    def _relative_to_nifty(self, sector_conditions: Mapping[str, SectorCondition],
                           nifty: Optional[dict], as_of: date, indices, nifty_candles) -> dict:
        out = {}
        nifty_momentum = nifty.get("momentum_pct") if nifty else None
        for sector, cond in sector_conditions.items():
            entry = {
                "sector": sector,
                "available": cond.available,
                "source": cond.source,
                "is_proxy": cond.is_proxy,
                "sector_momentum_pct": round(cond.momentum_pct, 6) if cond.momentum_pct is not None else None,
                "nifty_momentum_pct": round(nifty_momentum, 6) if nifty_momentum is not None else None,
                "relative_pct": None,
                "relative_score": None,
                "note": "",
            }
            relative = (aligned_momentum(indices.get(cond.index_symbol, ()), nifty_candles,
                                         as_of, int(self.cfg["momentum_window"]))
                        if cond.available and nifty else None)
            if relative is not None:
                entry["relative_pct"] = relative
                entry["relative_score"] = round(
                    clamp(relative / 0.05 * 100.0, -100.0, 100.0), 2)
                entry["note"] = ("Outperforming NIFTY" if entry["relative_pct"] > 0
                                 else "Underperforming NIFTY" if entry["relative_pct"] < 0
                                 else "In line with NIFTY")
            elif nifty is None:
                entry["note"] = "NIFTY 50 candles unavailable for relative performance."
            elif not cond.available:
                entry["note"] = cond.note or "Sector candles unavailable."
            else:
                entry["note"] = "Insufficient momentum evidence."
            out[sector] = entry
        return out

    # --------------------------------------------------------------- breadth
    def _sector_breadth(self, sector_membership: Mapping[str, Sequence[SectorMembership]],
                        stock_candles: Mapping[str, Sequence[Candle]],
                        as_of: date) -> dict:
        min_symbols = int(self.cfg.get("min_breadth_symbols", 5))
        out = {}
        for sector in SECTORS:
            members = self._members_at(sector_membership.get(sector, ()), as_of)
            candles_by_symbol = {sym: stock_candles.get(sym, []) for sym in members}
            advances, declines, unchanged = advance_decline(candles_by_symbol, as_of)
            total = advances + declines + unchanged
            b = SectorBreadth(advances=advances, declines=declines, unchanged=unchanged,
                              symbol_count=total)
            if total < min_symbols:
                b.note = (f"Only {total} member(s) with session-close pairs; "
                          f"need >= {min_symbols}.")
                out[sector] = self._breadth_to_dict(b)
                continue
            b.available = True
            if declines > 0:
                b.ratio = advances / declines
            elif advances > 0:
                b.ratio = float(advances)
            else:
                b.ratio = 0.0
            b.ratio_score = 100.0 * (advances - declines) / total
            b.note = (f"{advances} advancing / {declines} declining / "
                      f"{unchanged} unchanged (ratio {b.ratio:.2f}).")
            out[sector] = self._breadth_to_dict(b)
        return out

    # --------------------------------------------------------------- reporting
    @staticmethod
    def _index_summary(symbol: str, candles: Sequence[Candle],
                       as_of: date) -> Optional[dict]:
        candles = dated_candles(candles, as_of)
        if not candles or not SectorIntelligenceEngine._fresh(candles[-1].trade_date, as_of, 3):
            return None
        close_series = [c.close / 100.0 for c in candles]
        mom = rate_of_change(close_series, 5)
        return {
            "symbol": symbol,
            "available": True,
            "close_inr": round(close_series[-1], 4),
            "momentum_pct": round(mom, 6) if mom is not None else None,
            "candle_count": len(candles),
            "last_date": candles[-1].trade_date.isoformat(),
        }

    @staticmethod
    def _cond_to_dict(cond: SectorCondition) -> dict:
        return {
            "sector": cond.sector,
            "available": cond.available,
            "source": cond.source,
            "index_symbol": cond.index_symbol,
            "is_proxy": cond.is_proxy,
            "close_inr": round(cond.close_inr, 4) if cond.close_inr is not None else None,
            "momentum_pct": round(cond.momentum_pct, 6) if cond.momentum_pct is not None else None,
            "momentum_score": round(cond.momentum_score, 2) if cond.momentum_score is not None else None,
            "volatility": round(cond.volatility, 6) if cond.volatility is not None else None,
            "volatility_class": cond.volatility_class,
            "candle_count": cond.candle_count,
            "last_date": cond.last_date.isoformat() if cond.last_date else None,
            "session_age": cond.session_age,
            "fresh": cond.fresh,
            "member_count": cond.member_count,
            "members_with_evidence": cond.members_with_evidence,
            "note": cond.note,
        }

    @staticmethod
    def _breadth_to_dict(b: SectorBreadth) -> dict:
        return {
            "advances": b.advances,
            "declines": b.declines,
            "unchanged": b.unchanged,
            "ratio": round(b.ratio, 4) if b.ratio is not None else None,
            "ratio_score": round(b.ratio_score, 2) if b.ratio_score is not None else None,
            "symbol_count": b.symbol_count,
            "available": b.available,
            "note": b.note,
        }

    def _disclosures(self) -> list[str]:
        return [
            "Sector intelligence is PAPER research only. No orders are placed and no broker is contacted.",
            "Sector momentum and rankings are deterministic heuristics, not validated probabilities or investment advice.",
            "Dated sector membership is used point-in-time; a symbol only counts when its membership covers as_of.",
            "Official NSE sector indices are used when candles exist in the cache; otherwise an equal-weighted "
            "calculated proxy over member stocks is reported explicitly as a proxy.",
            "Nothing is fabricated: sectors without official indices or enough member evidence are marked unavailable.",
        ]
