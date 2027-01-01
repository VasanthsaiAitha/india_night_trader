"""Ranking-Before-Admission shadow experiment (PAPER research only).

Compares two *hypothetical* admission policies over the same decision cycles:

``first_eligible`` (A) -- mirrors the live decision engine: candidates are taken
in arrival order until a slot is consumed, exactly as
``PaperStrategySession._can_enter`` does today.

``ranked`` (B) -- collects every candidate that is simultaneously available at
that cycle's decision timestamp, ranks them with information available *at that
instant*, then allocates the same number of slots to the highest-ranked ones.

Both policies see the identical budget, risk, position, concurrency and daily
entry limits, so the only difference under test is admission order.

Anti-look-ahead guarantees
--------------------------
* Each cycle is fed a frozen candidate snapshot. A candidate's evidence is never
  re-read at allocation time.
* Ranking uses only scores derived from evidence available at the cycle
  timestamp; nothing from a later cycle can influence an earlier decision.
* A candidate whose evidence is stale or future-dated at the cycle timestamp is
  rejected on that cycle, exactly as the live freshness gate does.

What this module deliberately does NOT do
-----------------------------------------
It records *who would have been admitted*, *who was displaced* and *why*. It
does **not** compute hypothetical P&L for replacement trades: doing so would
require chronological replay of later prices for every candidate, and until that
evidence exists any profit figure would be fabricated. ``profitability_claimed``
is therefore always ``False`` and no P&L field is emitted.

Safety: disabled by default, no broker import, no network, no SQLite, no order
path. Snapshots are isolated JSON like the dynamic-selection shadow.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

from backend.core.file_io import atomic_write
from backend.core.paths import ROOT
from backend.core.market_time import NSE_CALENDAR

log = logging.getLogger(__name__)

DEFAULT_OUTPUT_ROOT = ROOT / "output" / "ranked-admission"

POLICY_FIRST_ELIGIBLE = "first_eligible"
POLICY_RANKED = "ranked"
POLICIES = (POLICY_FIRST_ELIGIBLE, POLICY_RANKED)


@dataclass(frozen=True)
class CycleCandidate:
    """One instrument as it stands at a single decision timestamp.

    ``score`` must already have been computed from evidence available at
    ``observed_at``; this class performs no evidence lookup of its own.
    """

    symbol: str
    score: Optional[float]
    price_paise: int
    quantity: int
    observed_at: datetime
    strategy: str
    evidence_status: str = "fresh"  # fresh | stale | future | missing
    detail: str = ""

    def sort_key(self) -> tuple:
        """Deterministic ordering: best score first, then symbol, then strategy."""
        # An unscored candidate is never preferred over a scored one.
        return (0 if self.score is not None else 1,
                -(self.score if self.score is not None else 0.0),
                self.symbol,
                self.strategy)


@dataclass
class AdmissionDecision:
    symbol: str
    strategy: str
    admitted: bool
    reason: str
    score: Optional[float]
    quantity: int
    rank: Optional[int] = None


@dataclass
class CycleRecord:
    cycle_at: str
    policy: str
    candidate_count: int
    decisions: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "cycle_at": self.cycle_at,
            "policy": self.policy,
            "candidate_count": self.candidate_count,
            "admitted_count": sum(1 for d in self.decisions if d.admitted),
            "decisions": [d.__dict__ for d in self.decisions],
        }


class RankedAdmissionShadow:
    """Replays decision cycles under both admission policies.

    ``max_concurrent_positions`` and ``max_daily_entries`` are supplied by the
    caller so the experiment runs against the *same* limits the live engine uses.
    """

    def __init__(self, *, output_root: Optional[Path] = None):
        self.output_root = Path(output_root) if output_root else DEFAULT_OUTPUT_ROOT

    # ------------------------------------------------------------------ core
    def _admit_first_eligible(self, candidates: Sequence[CycleCandidate],
                              free_slots: int, daily_remaining: int) -> list[AdmissionDecision]:
        """Policy A: arrival order, first-come-first-served (mirrors production)."""
        decisions: list[AdmissionDecision] = []
        slots, entries = free_slots, daily_remaining
        for idx, c in enumerate(candidates):
            if c.evidence_status != "fresh":
                decisions.append(AdmissionDecision(
                    c.symbol, c.strategy, False,
                    f"Evidence {c.evidence_status} at decision time; not eligible.",
                    c.score, c.quantity))
                continue
            if slots <= 0:
                decisions.append(AdmissionDecision(
                    c.symbol, c.strategy, False,
                    f"No concurrent slot (max {free_slots} reached).",
                    c.score, c.quantity, idx + 1))
                continue
            if entries <= 0:
                decisions.append(AdmissionDecision(
                    c.symbol, c.strategy, False,
                    "Max daily entries reached.", c.score, c.quantity, idx + 1))
                continue
            if c.quantity < 1:
                decisions.append(AdmissionDecision(
                    c.symbol, c.strategy, False,
                    "Budget cannot fund one share plus modeled costs.",
                    c.score, c.quantity, idx + 1))
                continue
            slots -= 1
            entries -= 1
            decisions.append(AdmissionDecision(
                c.symbol, c.strategy, True, "Admitted (first eligible in arrival order).",
                c.score, c.quantity, idx + 1))
        return decisions

    def _admit_ranked(self, candidates: Sequence[CycleCandidate],
                      free_slots: int, daily_remaining: int) -> list[AdmissionDecision]:
        """Policy B: rank the whole simultaneous set, then allocate slots."""
        eligible = [c for c in candidates if c.evidence_status == "fresh"]
        rejected = [c for c in candidates if c.evidence_status != "fresh"]
        ordered = sorted(eligible, key=lambda c: c.sort_key())

        decisions: list[AdmissionDecision] = [
            AdmissionDecision(c.symbol, c.strategy, False,
                              f"Evidence {c.evidence_status} at decision time; not eligible.",
                              c.score, c.quantity)
            for c in rejected
        ]

        slots, entries = free_slots, daily_remaining
        for rank, c in enumerate(ordered, start=1):
            if c.quantity < 1:
                decisions.append(AdmissionDecision(
                    c.symbol, c.strategy, False,
                    "Budget cannot fund one share plus modeled costs.",
                    c.score, c.quantity, rank))
                continue
            if slots <= 0:
                decisions.append(AdmissionDecision(
                    c.symbol, c.strategy, False,
                    f"Out-ranked: no concurrent slot remains (max {free_slots}).",
                    c.score, c.quantity, rank))
                continue
            if entries <= 0:
                decisions.append(AdmissionDecision(
                    c.symbol, c.strategy, False,
                    "Out-ranked: max daily entries reached.", c.score, c.quantity, rank))
                continue
            slots -= 1
            entries -= 1
            decisions.append(AdmissionDecision(
                c.symbol, c.strategy, True,
                f"Admitted (rank {rank} of {len(ordered)} simultaneous candidates).",
                c.score, c.quantity, rank))
        return decisions

    # ----------------------------------------------------------------- replay
    def replay(
        self,
        cycles: Sequence[Sequence[CycleCandidate]],
        *,
        max_concurrent_positions: int,
        max_daily_entries: int,
        as_of: Optional[date] = None,
        now: Optional[datetime] = None,
        persist: bool = False,
    ) -> dict:
        """Replay ``cycles`` under both policies and diff the outcomes.

        ``cycles`` is an ordered list of decision cycles; each cycle is a frozen
        list of candidates available at that timestamp. Concurrency slots are
        released by the caller between cycles (the live engine exits positions
        during the session), so each cycle is evaluated independently.
        """
        if max_concurrent_positions < 1 or max_daily_entries < 1:
            raise ValueError("Concurrency and daily-entry limits must be >= 1")

        stamp = (now or datetime.now(timezone.utc))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)

        per_policy: dict[str, list[CycleRecord]] = {p: [] for p in POLICIES}
        for cycle in cycles:
            frozen = list(cycle)
            cycle_at = (max((c.observed_at for c in frozen), default=stamp)
                        .astimezone(timezone.utc).isoformat())
            for policy in POLICIES:
                fn = (self._admit_first_eligible if policy == POLICY_FIRST_ELIGIBLE
                      else self._admit_ranked)
                per_policy[policy].append(CycleRecord(
                    cycle_at=cycle_at, policy=policy, candidate_count=len(frozen),
                    decisions=fn(frozen, max_concurrent_positions, max_daily_entries)))

        comparison = self._compare(per_policy)
        payload = {
            "as_of": (as_of or stamp.astimezone(timezone.utc).date()).isoformat(),
            "generated_at": stamp.astimezone(timezone.utc).isoformat(),
            "max_concurrent_positions": max_concurrent_positions,
            "max_daily_entries": max_daily_entries,
            "cycle_count": len(cycles),
            "policies": {p: [r.to_dict() for r in recs] for p, recs in per_policy.items()},
            "comparison": comparison,
            "profitability_claimed": False,
            "disclaimer": (
                "Hypothetical admission comparison only. Records which candidates "
                "would have been admitted, rejected or displaced. No hypothetical "
                "P&L is computed for replacement trades because chronological replay "
                "evidence for later prices does not yet exist."
            ),
            "is_shadow": True,
            "paper_only": True,
            "baseline_untouched": True,
        }
        if persist:
            self._persist(payload)
        return payload

    # -------------------------------------------------------------- comparison
    def _compare(self, per_policy: Mapping[str, Sequence[CycleRecord]]) -> dict:
        a = {p: [] for p in POLICIES}
        for policy, records in per_policy.items():
            for rec in records:
                for d in rec.decisions:
                    if d.admitted:
                        a[policy].append((rec.cycle_at, d.symbol, d.strategy))

        set_a = {(s, st) for _, s, st in a[POLICY_FIRST_ELIGIBLE]}
        set_b = {(s, st) for _, s, st in a[POLICY_RANKED]}
        displaced = sorted(set_a - set_b)
        promoted = sorted(set_b - set_a)

        cycles_with_divergence = 0
        for rec_a, rec_b in zip(per_policy[POLICY_FIRST_ELIGIBLE], per_policy[POLICY_RANKED]):
            admitted_a = {d.symbol for d in rec_a.decisions if d.admitted}
            admitted_b = {d.symbol for d in rec_b.decisions if d.admitted}
            if admitted_a != admitted_b:
                cycles_with_divergence += 1

        return {
            "admitted_first_eligible": len(a[POLICY_FIRST_ELIGIBLE]),
            "admitted_ranked": len(a[POLICY_RANKED]),
            "cycle_count": len(per_policy[POLICY_FIRST_ELIGIBLE]),
            "cycles_with_divergence": cycles_with_divergence,
            "would_have_displaced": [
                {"symbol": s, "strategy": st} for s, st in displaced],
            "would_have_promoted": [
                {"symbol": s, "strategy": st} for s, st in promoted],
            "interpretation": (
                "Ranked admission changes which candidates receive limited slots when "
                "more candidates are simultaneously available than there are slots. "
                "This is a selection comparison, not a performance claim."
            ),
        }

    # ------------------------------------------------------------ persistence
    def _persist(self, payload: dict) -> Path:
        day_dir = self.output_root / payload["as_of"]
        day_dir.mkdir(parents=True, exist_ok=True)
        generated = payload["generated_at"].replace("-", "").replace(":", "").split(".")[0][:15] + "Z"
        token = hashlib.sha256(
            json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:12]
        path = day_dir / f"{generated}_{token}.json"
        atomic_write(path, json.dumps(payload, indent=2, default=str))
        return path

    def latest(self) -> Optional[dict]:
        if not self.output_root.exists():
            return None
        candidates = sorted(self.output_root.rglob("*.json"), reverse=True)
        for path in candidates:
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
        return None


def build_cycle_from_scan(scan_report: Mapping, *, observed_at: datetime) -> list[CycleCandidate]:
    """Adapt a :class:`DynamicScanner` report into a frozen admission cycle.

    Only the ranking evidence already present in the scan is used; nothing is
    re-read from the cache, so the cycle cannot see beyond ``as_of``.
    """
    out: list[CycleCandidate] = []
    for item in list(scan_report.get("selected", [])) + list(scan_report.get("rejected", [])):
        score = item.get("score")
        freshness = item.get("data_freshness") or {}
        status = freshness.get("daily_freshness_status", "fresh")
        if status not in ("fresh", "stale", "future", "missing"):
            status = "missing"
        qty = item.get("quantity_available")
        out.append(CycleCandidate(
            symbol=item.get("symbol") or "",
            score=float(score) if score is not None else None,
            price_paise=int(round(float((item.get("estimated_costs") or {}).get(
                "reference_price_inr", 0)) * 100)),
            quantity=int(qty) if qty else 0,
            observed_at=observed_at,
            strategy=str(item.get("symbol") or ""),
            evidence_status=status,
            detail=item.get("rejection_reason") or "",
        ))
    return out