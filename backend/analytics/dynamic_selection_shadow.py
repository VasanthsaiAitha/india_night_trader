"""Dynamic Stock Selection Shadow — research-only evaluation of the dynamic scanner.

Records which stocks the dynamic scanner would select independently for a
virtual budget, without touching the baseline PAPER session. The fixed 14-symbol
watchlist, baseline trades, positions, risk limits and orders are never modified:
this module has no reference to the session, the controller, the broker or the
order path. Snapshots are persisted as isolated JSON under
``output/dynamic-selection/<date>/`` and read back by the dashboard API.

Safety properties
-----------------
* Disabled by default: nothing runs unless the operator explicitly triggers a
  research run (dashboard button or authenticated API call).
* No broker contact and no external downloads: the default runner reads only the
  locally cached NSE master and the local historical candle cache.
* Scores are rankings, not probabilities of profit, and no hypothetical
  profitability is claimed: comparing selections against later outcomes would
  require chronological market data and replay, which is out of scope here.
* NO SUITABLE STOCKS is a valid recorded outcome.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping, Optional, Sequence

from backend.core.file_io import atomic_write
from backend.core.paths import ROOT
from backend.market_data.cache import Candle, HistoricalCache
from backend.market_data.dynamic_scan import DynamicScanner

log = logging.getLogger(__name__)

DEFAULT_OUTPUT_ROOT = ROOT / "output" / "dynamic-selection"
_FILENAME = re.compile(r"^\d{8}T\d{6}Z_[0-9a-f]{12}\.json$")


class DynamicSelectionShadow:
    """Runs the dynamic scanner for a virtual budget and persists the snapshot.

    ``output_root`` must be a disposable or ignored directory in tests; the
    default is ``output/dynamic-selection`` which is inside the ignored
    ``output`` tree.
    """

    def __init__(self, *, output_root: Optional[Path] = None, scanner_config=None):
        self.output_root = Path(output_root) if output_root else DEFAULT_OUTPUT_ROOT
        self.scanner_config = dict(scanner_config) if scanner_config else None

    # ------------------------------------------------------------------ runs
    def run(
        self,
        *,
        budget_inr,
        instruments: Mapping[str, dict],
        baseline_symbols: Sequence[str] = (),
        daily_provider=None,
        intraday_provider=None,
        quote_provider=None,
        coverage_provider=None,
        market_evidence: Optional[Mapping[str, object]] = None,
        sector_map: Optional[Mapping[str, str]] = None,
        sector_performance: Optional[Mapping[str, Mapping[str, object]]] = None,
        as_of: Optional[date] = None,
        now: Optional[datetime] = None,
    ) -> dict:
        """Execute one research scan and persist its snapshot.

        Every provider is optional and injected. When omitted, the scanner
        reports the corresponding evidence as missing; nothing is fabricated
        and no network request is made.
        """
        scanner = DynamicScanner(
            instruments,
            config=self.scanner_config,
            daily_candles=daily_provider,
            intraday_candles=intraday_provider,
            quotes=quote_provider,
            coverage=coverage_provider,
            market_evidence=market_evidence,
            sector_map=sector_map,
            sector_performance=sector_performance,
            as_of=as_of,
            now=now,
        )
        report = scanner.scan(budget_inr)
        payload = report.to_dict()
        baseline = [str(symbol) for symbol in (baseline_symbols or [])]
        selected_symbols = [item["symbol"] for item in payload["selected"]]
        baseline_set = set(baseline)
        selected_set = set(selected_symbols)
        payload["baseline_comparison"] = {
            "baseline_symbols": baseline,
            "baseline_size": len(baseline_set),
            "selected_symbols": selected_symbols,
            "selected_size": len(selected_set),
            "overlap": sorted(baseline_set & selected_set),
            "dynamic_only": sorted(selected_set - baseline_set),
            "baseline_only": sorted(baseline_set - selected_set),
            "note": (
                "Comparison of selections only. The baseline watchlist, trades, "
                "positions, risk limits and orders are unchanged by this shadow "
                "evaluation. No profitability claim is made: comparing outcomes "
                "would require chronological market data and replay."
            ),
        }
        payload["is_shadow"] = True
        payload["paper_only"] = True
        payload["baseline_untouched"] = True
        self._persist(payload)
        return payload

    # ------------------------------------------------------------ persistence
    def _persist(self, payload: dict) -> Path:
        day_dir = self.output_root / payload["as_of"]
        day_dir.mkdir(parents=True, exist_ok=True)
        generated = payload.get("generated_at") or datetime.now(timezone.utc).isoformat()
        stamp = generated.replace("-", "").replace(":", "").split(".")[0][:15] + "Z"
        # Deterministic, collision-safe filename from the generation instant.
        digest = json.dumps(payload, sort_keys=True, default=str)
        token = hashlib.sha256(digest.encode("utf-8")).hexdigest()[:12]
        path = day_dir / f"{stamp}_{token}.json"
        if not _FILENAME.match(path.name):  # pragma: no cover - defensive
            raise ValueError("Refusing to write outside the snapshot naming pattern.")
        atomic_write(path, json.dumps(payload, indent=2, default=str))
        return path

    def latest(self, as_of: Optional[date] = None) -> Optional[dict]:
        """Return the most recent persisted snapshot, or None."""
        if not self.output_root.exists():
            return None
        if as_of is None:
            # Snapshots live under <root>/<date>/; search all dated directories.
            candidates = sorted(
                (path for path in self.output_root.rglob("*.json")
                 if _FILENAME.match(path.name)),
                reverse=True,
            )
        else:
            root = self.output_root / as_of.isoformat()
            candidates = sorted(
                (path for path in root.glob("*.json") if _FILENAME.match(path.name)),
                reverse=True,
            ) if root.exists() else []
        if not candidates:
            return None
        try:
            return json.loads(candidates[0].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.warning("Corrupt dynamic selection snapshot %s", candidates[0])
            return None

    def history(self, limit: int = 20) -> list[dict]:
        """Return recent snapshots (newest first) across all dates."""
        if not self.output_root.exists():
            return []
        paths = sorted(
            (path for path in self.output_root.rglob("*.json")
             if _FILENAME.match(path.name)),
            reverse=True,
        )
        result = []
        for path in paths[: max(1, int(limit))]:
            try:
                result.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return result


def resolve_daily_provider(cache: HistoricalCache, instruments: Mapping[str, dict],
                           as_of: date, lookback_days: int = 90):
    """Daily provider that resolves symbols from the instrument master."""
    start = as_of - timedelta(days=lookback_days)
    by_token = {
        str(token): str(value["symbol"])
        for token, value in instruments.items()
        if isinstance(value, Mapping) and value.get("symbol")
    }

    def provider(token: str) -> list[Candle]:
        symbol = by_token.get(str(token))
        if symbol is None:
            return []
        return cache.load_candles_daily(symbol, str(token), start, as_of)

    return provider
