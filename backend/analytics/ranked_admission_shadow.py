"""PAPER research comparison of arrival-order and ranked admission.

Cycles are anchored to their first candidate's timestamp. Each policy carries
its own open positions and India trading-date entry count. Exit timestamps are
supplied by the caller. The replay emits admission decisions without P&L.
"""

from __future__ import annotations

import hashlib
import json
from math import isfinite
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Mapping, Optional, Sequence

from backend.core.file_io import atomic_write
from backend.core.paths import ROOT
from backend.core.market_time import IST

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
    exit_at: Optional[datetime] = None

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


def _utc(stamp: datetime) -> datetime:
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)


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
        """Evaluate chronological frozen cycles up to the replay horizon.

        The first candidate anchors each cycle. Later observations in that
        cycle are ineligible. A position occupies a slot until its explicit
        exit time. Missing exit times keep the position open.
        """
        if max_concurrent_positions < 1 or max_daily_entries < 1:
            raise ValueError("Concurrency and daily-entry limits must be >= 1")

        stamp = _utc(now or datetime.now(timezone.utc))
        horizon = as_of or stamp.astimezone(IST).date()
        per_policy: dict[str, list[CycleRecord]] = {p: [] for p in POLICIES}
        positions: dict[str, dict] = {p: {} for p in POLICIES}
        entries = dict.fromkeys(POLICIES, 0)
        previous_at = None
        trading_date = None

        for cycle in cycles:
            if not cycle:
                raise ValueError("Decision cycles must contain at least one candidate.")
            cycle_at = _utc(cycle[0].observed_at)
            if previous_at is not None and cycle_at <= previous_at:
                raise ValueError("Decision cycle timestamps must strictly increase.")
            previous_at = cycle_at
            day = cycle_at.astimezone(IST).date()
            if day != trading_date:
                entries = dict.fromkeys(POLICIES, 0)
                trading_date = day

            candidates = {}
            for candidate in cycle:
                key = (candidate.symbol, candidate.strategy)
                if key in candidates:
                    raise ValueError("Each symbol and strategy pair must be unique within a cycle.")
                if candidate.score is not None and not isfinite(candidate.score):
                    raise ValueError("Candidate scores must be finite.")
                observed = _utc(candidate.observed_at)
                exit_at = _utc(candidate.exit_at) if candidate.exit_at is not None else None
                if exit_at is not None and exit_at <= cycle_at:
                    raise ValueError("A candidate exit must occur after its decision cycle.")
                status = candidate.evidence_status
                if observed > cycle_at or cycle_at > stamp or day > horizon:
                    status = "future"
                candidates[key] = replace(candidate, evidence_status=status, exit_at=exit_at)

            for policy in POLICIES:
                active = {key: exit_at for key, exit_at in positions[policy].items()
                          if exit_at is None or exit_at > cycle_at}
                available = [
                    replace(candidate, evidence_status="already open")
                    if key in active and candidate.evidence_status == "fresh" else candidate
                    for key, candidate in candidates.items()
                ]
                admit = self._admit_first_eligible if policy == POLICY_FIRST_ELIGIBLE else self._admit_ranked
                decisions = admit(available, max_concurrent_positions - len(active),
                                  max_daily_entries - entries[policy])
                for decision in decisions:
                    if decision.admitted:
                        key = (decision.symbol, decision.strategy)
                        active[key] = candidates[key].exit_at
                        entries[policy] += 1
                positions[policy] = active
                per_policy[policy].append(CycleRecord(
                    cycle_at=cycle_at.isoformat(), policy=policy,
                    candidate_count=len(cycle), decisions=decisions))

        comparison = self._compare(per_policy)
        payload = {
            "as_of": horizon.isoformat(),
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
        admitted_counts = dict.fromkeys(POLICIES, 0)
        displaced = []
        promoted = []
        cycles_with_divergence = 0
        for first, ranked in zip(per_policy[POLICY_FIRST_ELIGIBLE], per_policy[POLICY_RANKED]):
            admitted_first = {(d.symbol, d.strategy) for d in first.decisions if d.admitted}
            admitted_ranked = {(d.symbol, d.strategy) for d in ranked.decisions if d.admitted}
            admitted_counts[POLICY_FIRST_ELIGIBLE] += len(admitted_first)
            admitted_counts[POLICY_RANKED] += len(admitted_ranked)
            if admitted_first != admitted_ranked:
                cycles_with_divergence += 1
            displaced.extend(
                {"cycle_at": first.cycle_at, "symbol": symbol, "strategy": strategy}
                for symbol, strategy in sorted(admitted_first - admitted_ranked)
            )
            promoted.extend(
                {"cycle_at": ranked.cycle_at, "symbol": symbol, "strategy": strategy}
                for symbol, strategy in sorted(admitted_ranked - admitted_first)
            )

        return {
            "admitted_first_eligible": admitted_counts[POLICY_FIRST_ELIGIBLE],
            "admitted_ranked": admitted_counts[POLICY_RANKED],
            "cycle_count": len(per_policy[POLICY_FIRST_ELIGIBLE]),
            "cycles_with_divergence": cycles_with_divergence,
            "would_have_displaced": displaced,
            "would_have_promoted": promoted,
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
        status = freshness.get("daily_freshness_status", "missing")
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