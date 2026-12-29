"""Persistent, single-worker news monitoring scheduler.

The scheduler is disabled by default and is owned by the local application
lifespan. Activation is an explicit operator action. Scheduled live provider
refreshes are additionally gated by the code-owned provider permission matrix;
while any enabled provider lacks verified automated-collection and archival
permission, scheduled refreshes are recorded as ``permission_blocked`` and no
provider request is made. Stored-event reports and dashboard alert evaluation
can still run while live collection is blocked.

A SQLite lease with heartbeat serializes ticks across workers. A second worker
cannot execute tasks while another worker's lease is active, and can take over
once the stored lease has expired (for example after a crash). The scheduler
never sends external notifications and never touches trading/execution state.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import threading
import time
from datetime import date, datetime, time as dt_time, timedelta
from typing import Any, Callable, Mapping

from backend.core.market_time import IST, UTC, NSE_CALENDAR
from backend.news.permissions import collection_gate
from backend.news.text import clean_label, iso_utc, parse_aware_timestamp, parse_stored_utc

logger = logging.getLogger(__name__)

DEFAULT_SCHEDULER_SETTINGS: dict[str, Any] = {
    "refresh_enabled": True,
    "refresh_interval_minutes": 15,
    "alerts_enabled": True,
    "alert_interval_minutes": 15,
    "generate_reports": True,
    "premarket_enabled": True,
    "premarket_time_ist": "08:30",
    "intraday_enabled": True,
    "intraday_interval_minutes": 60,
    "eod_enabled": True,
    "eod_time_ist": "15:45",
    "market_open_time_ist": "09:15",
    "market_close_time_ist": "15:30",
    "trading_day_only": True,
    "audit_retention_days": 90,
}

_BOOL_FIELDS = (
    "refresh_enabled",
    "alerts_enabled",
    "generate_reports",
    "premarket_enabled",
    "intraday_enabled",
    "eod_enabled",
    "trading_day_only",
)
_TIME_FIELDS = (
    "premarket_time_ist",
    "eod_time_ist",
    "market_open_time_ist",
    "market_close_time_ist",
)
_INT_RANGES = {
    "refresh_interval_minutes": (5, 240),
    "alert_interval_minutes": (5, 240),
    "intraday_interval_minutes": (15, 240),
    "audit_retention_days": (7, 3650),
}
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class SchedulerStateError(Exception):
    """Scheduler control action is not valid in the current persisted state."""


def _parse_hhmm(value: Any, field_name: str) -> dt_time:
    text = str(value or "").strip()
    match = _TIME_RE.match(text)
    if not match:
        raise ValueError(f"{field_name} must use 24-hour HH:MM format.")
    return dt_time(hour=int(match.group(1)), minute=int(match.group(2)))


def _format_hhmm(value: dt_time) -> str:
    return f"{value.hour:02d}:{value.minute:02d}"


def validate_scheduler_settings(
    payload: Mapping[str, Any] | None,
    *,
    current: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if payload is not None and not isinstance(payload, Mapping):
        raise ValueError("Scheduler settings must be a JSON object.")
    candidate = dict(DEFAULT_SCHEDULER_SETTINGS)
    if current:
        for key in candidate:
            if key in current:
                candidate[key] = current[key]
    if payload:
        for key in payload:
            if key not in candidate:
                raise ValueError(f"Unknown scheduler setting: {key}.")
            candidate[key] = payload[key]
    validated: dict[str, Any] = {}
    for key, value in candidate.items():
        if key in _BOOL_FIELDS:
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be a boolean.")
            validated[key] = value
        elif key in _INT_RANGES:
            low, high = _INT_RANGES[key]
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{key} must be an integer.")
            if not (low <= value <= high):
                raise ValueError(f"{key} must be between {low} and {high}.")
            validated[key] = int(value)
        elif key in _TIME_FIELDS:
            validated[key] = _format_hhmm(_parse_hhmm(value, key))
        else:  # pragma: no cover - defensive future-proofing
            raise ValueError(f"Unsupported scheduler setting: {key}.")
    premarket = _parse_hhmm(validated["premarket_time_ist"], "premarket_time_ist")
    market_open = _parse_hhmm(validated["market_open_time_ist"], "market_open_time_ist")
    market_close = _parse_hhmm(validated["market_close_time_ist"], "market_close_time_ist")
    eod = _parse_hhmm(validated["eod_time_ist"], "eod_time_ist")
    if not (premarket <= market_open):
        raise ValueError("premarket_time_ist must not be later than market_open_time_ist.")
    if not (market_open < market_close):
        raise ValueError("market_open_time_ist must be earlier than market_close_time_ist.")
    if not (eod >= market_close):
        raise ValueError("eod_time_ist must not be earlier than market_close_time_ist.")
    open_minutes = market_open.hour * 60 + market_open.minute
    close_minutes = market_close.hour * 60 + market_close.minute
    if validated["intraday_interval_minutes"] > (close_minutes - open_minutes):
        raise ValueError(
            "intraday_interval_minutes must not exceed the configured market session length."
        )
    return validated


def _compact_gate(gate: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "eligible": bool(gate.get("eligible")),
        "requested_provider_ids": list(gate.get("requested_provider_ids") or []),
        "allowed_provider_ids": list(gate.get("allowed_provider_ids") or []),
        "blocked_provider_ids": [
            str(item.get("provider_id")) for item in gate.get("blocked_providers") or []
        ],
        "reason": str(gate.get("reason") or ""),
        "next_action": str(gate.get("next_action") or ""),
    }


def _compact_alert_evaluation(evaluation: Mapping[str, Any] | None) -> dict[str, Any]:
    evaluation = evaluation or {}
    error = evaluation.get("error")
    counts = evaluation.get("counts") or {}
    unread = evaluation.get("unread")
    if unread is None:
        unread = counts.get("unread") if isinstance(counts, Mapping) else 0
    return {
        "evaluated": error is None,
        "enabled": bool(evaluation.get("enabled", True)),
        "scanned_events": int(evaluation.get("scanned_events") or 0),
        "created_count": int(evaluation.get("created_count") or 0),
        "updated_count": int(evaluation.get("updated_count") or 0),
        "unread": int(unread or 0),
        "error": error,
    }


class Scheduler:
    """Persistent single-worker scheduler for news monitoring tasks."""

    def __init__(
        self,
        service,
        *,
        permission_lookup: Callable[[str], Mapping[str, Any]] | None = None,
        calendar=None,
        worker_id: str | None = None,
    ) -> None:
        self.service = service
        self.journal = service.journal
        self._permission_lookup = permission_lookup
        self._calendar = calendar or NSE_CALENDAR
        self.worker_id = worker_id or f"news-worker-{os.getpid()}-{secrets.token_hex(5)}"
        self._tick_lock = threading.Lock()

    # ----------------------------------------------------------- helpers
    def _reference_now(self, value: datetime | str | None = None) -> datetime:
        if isinstance(value, str):
            return parse_aware_timestamp(value, field_name="now")
        if isinstance(value, datetime):
            return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
        return self.service._reference_now()

    def _now_iso(self) -> str:
        return iso_utc(self._reference_now())

    def _permission_gate(self) -> dict[str, Any]:
        return collection_gate(
            self.service.settings.enabled_provider_ids,
            lookup=self._permission_lookup,
        )

    def settings(self) -> dict[str, Any]:
        stored = self.journal.scheduler_settings()
        return validate_scheduler_settings(None, current=stored)

    def update_settings(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise ValueError("Scheduler settings must be a JSON object.")
        allowed = set(DEFAULT_SCHEDULER_SETTINGS)
        unknown = [str(key) for key in payload if key not in allowed]
        if unknown:
            raise ValueError(f"Unknown scheduler setting: {unknown[0]}.")
        current = self.settings()
        validated = validate_scheduler_settings(payload, current=current)
        self.journal.save_scheduler_settings(validated, updated_at=self._now_iso())
        return self.status()

    def _is_trading_day(self, local_date: date) -> bool:
        return bool(self._calendar.is_trading_day(local_date))

    def _next_trading_day(self, local_date: date) -> date:
        return self._calendar.next_trading_day(local_date)

    def _parse_stored(self, value: Any) -> datetime | None:
        if not value:
            return None
        try:
            return parse_stored_utc(str(value))
        except (TypeError, ValueError):
            return None

    def _latest_runs_by_type(self, *, limit: int = 20) -> dict[str, dict[str, Any]]:
        runs = self.journal.list_scheduler_runs(limit=limit)
        latest: dict[str, dict[str, Any]] = {}
        for run in runs:
            latest.setdefault(str(run.get("task_type")), run)
        return latest

    def _run_on_local_date(
        self,
        run: Mapping[str, Any] | None,
        local_date: date,
    ) -> bool:
        if not run:
            return False
        started = self._parse_stored(run.get("started_at"))
        return started is not None and started.astimezone(IST).date() == local_date

    def _seconds_since(self, run: Mapping[str, Any] | None, reference: datetime) -> float | None:
        if not run:
            return None
        started = self._parse_stored(run.get("started_at"))
        if started is None:
            return None
        return max(0.0, (reference - started).total_seconds())

    def _next_daily_at(
        self,
        local_now: datetime,
        scheduled: dt_time,
        *,
        trading_day_only: bool,
    ) -> datetime:
        today = local_now.date()
        if trading_day_only:
            active_day = self._is_trading_day(today)
            if active_day and local_now.time() <= scheduled:
                target_date = today
            else:
                target_date = self._next_trading_day(today)
        else:
            target_date = today if local_now.time() <= scheduled else today + timedelta(days=1)
        return datetime.combine(target_date, scheduled, tzinfo=IST).astimezone(UTC)

    def _next_intraday_at(
        self,
        local_now: datetime,
        settings: Mapping[str, Any],
        *,
        trading_day_only: bool,
    ) -> datetime | None:
        if not settings.get("intraday_enabled") or not settings.get("generate_reports"):
            return None
        open_time = _parse_hhmm(settings["market_open_time_ist"], "market_open_time_ist")
        close_time = _parse_hhmm(settings["market_close_time_ist"], "market_close_time_ist")
        interval_minutes = int(settings["intraday_interval_minutes"])
        today = local_now.date()

        def first_slot(target_date: date) -> datetime:
            base = datetime.combine(target_date, open_time, tzinfo=IST)
            return (base + timedelta(minutes=interval_minutes)).astimezone(UTC)

        def day_eligible(candidate_date: date) -> bool:
            return (not trading_day_only) or self._is_trading_day(candidate_date)

        def next_eligible_day(candidate_date: date) -> date:
            return self._next_trading_day(candidate_date) if trading_day_only else candidate_date + timedelta(days=1)

        if day_eligible(today) and open_time <= local_now.time() <= close_time:
            open_dt = datetime.combine(today, open_time, tzinfo=IST)
            elapsed_minutes = int((local_now - open_dt).total_seconds() // 60)
            slot_number = max(1, (elapsed_minutes // interval_minutes) + 1)
            slot_dt = open_dt + timedelta(minutes=slot_number * interval_minutes)
            close_dt = datetime.combine(today, close_time, tzinfo=IST)
            if slot_dt <= close_dt:
                return slot_dt.astimezone(UTC)
        target_date = today if day_eligible(today) and local_now.time() < (datetime.combine(today, open_time, tzinfo=IST) + timedelta(minutes=interval_minutes)).time() else next_eligible_day(today)
        if target_date == today and local_now.time() > close_time:
            target_date = next_eligible_day(today)
        while not day_eligible(target_date):
            target_date = next_eligible_day(target_date)
        return first_slot(target_date)

    def _lease_health(self, state: Mapping[str, Any], now: datetime) -> dict[str, Any]:
        lease_expires = self._parse_stored(state.get("lease_expires_at"))
        heartbeat = self._parse_stored(state.get("heartbeat_at"))
        lease_active = bool(
            state.get("worker_id") and lease_expires is not None and lease_expires > now
        )
        stale = bool(
            state.get("worker_id") and lease_expires is not None and lease_expires <= now
        )
        owned = bool(
            state.get("worker_id") == self.worker_id and lease_active
        )
        heartbeat_age = (
            max(0, int((now - heartbeat).total_seconds())) if heartbeat is not None else None
        )
        if not state.get("enabled"):
            health = "disabled"
        elif state.get("paused"):
            health = "paused"
        elif stale:
            health = "lease_stale"
        elif not lease_active:
            health = "waiting_for_worker"
        elif owned:
            health = "active"
        else:
            health = "other_worker"
        return {
            "worker_id": state.get("worker_id"),
            "this_worker_id": self.worker_id,
            "lease_expires_at": state.get("lease_expires_at"),
            "heartbeat_at": state.get("heartbeat_at"),
            "lease_active": lease_active,
            "owned_by_this_worker": owned,
            "heartbeat_age_seconds": heartbeat_age,
            "stale_lease_detected": stale,
            "health": health,
            "poll_seconds": int(self.service.settings.scheduler_poll_seconds),
            "lease_seconds": int(self.service.settings.scheduler_lease_seconds),
        }

    # ----------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        now = self._reference_now()
        now_iso = iso_utc(now)
        local_now = now.astimezone(IST)
        state = self.journal.scheduler_state()
        settings = self.settings()
        gate = self._permission_gate()
        runs = self.journal.list_scheduler_runs(limit=20)
        latest_by_type: dict[str, dict[str, Any]] = {}
        for run in runs:
            latest_by_type.setdefault(str(run.get("task_type")), run)
        worker = self._lease_health(state, now)
        trading_today = self._is_trading_day(local_now.date())
        trading_day_only = bool(settings["trading_day_only"])

        next_refresh_at = None
        refresh_due = False
        if settings["refresh_enabled"] and gate["eligible"]:
            last_attempt = self._parse_stored(state.get("last_refresh_attempt_at"))
            interval = timedelta(minutes=int(settings["refresh_interval_minutes"]))
            due_at = (last_attempt + interval) if last_attempt is not None else now
            refresh_due = due_at <= now
            next_refresh_at = iso_utc(max(now, due_at))
        next_premarket_at = (
            iso_utc(
                self._next_daily_at(
                    local_now,
                    _parse_hhmm(settings["premarket_time_ist"], "premarket_time_ist"),
                    trading_day_only=trading_day_only,
                )
            )
            if settings["premarket_enabled"] and settings["generate_reports"]
            else None
        )
        next_intraday_at = self._next_intraday_at(
            local_now, settings, trading_day_only=trading_day_only
        )
        next_eod_at = (
            iso_utc(
                self._next_daily_at(
                    local_now,
                    _parse_hhmm(settings["eod_time_ist"], "eod_time_ist"),
                    trading_day_only=trading_day_only,
                )
            )
            if settings["eod_enabled"] and settings["generate_reports"]
            else None
        )
        next_task_candidates = [
            value
            for value in (
                next_refresh_at,
                iso_utc(next_intraday_at) if next_intraday_at else None,
                next_premarket_at,
                next_eod_at,
            )
            if value
        ]
        active = bool(state.get("enabled")) and not bool(state.get("paused"))
        return {
            "generated_at": now_iso,
            "read_only": True,
            "triggers_provider_requests": False,
            "enabled": bool(state.get("enabled")),
            "paused": bool(state.get("paused")),
            "active": active,
            "health": worker["health"],
            "state": state,
            "settings": settings,
            "worker": worker,
            "permission_gate": gate,
            "live_collection": {
                "eligible": bool(gate["eligible"]),
                "status": (
                    "eligible"
                    if gate["eligible"]
                    else "blocked_permission_unverified"
                ),
                "reason": gate["reason"],
                "next_action": gate["next_action"],
                "requested_provider_ids": list(gate["requested_provider_ids"]),
                "blocked_providers": list(gate["blocked_providers"]),
            },
            "schedule": {
                "timezone": "Asia/Kolkata (IST)",
                "local_date": local_now.date().isoformat(),
                "local_time_ist": local_now.isoformat(),
                "trading_day_today": trading_today,
                "trading_day_only": trading_day_only,
                "refresh_due": refresh_due,
                "next_refresh_at": next_refresh_at,
                "next_premarket_at": next_premarket_at,
                "next_intraday_at": iso_utc(next_intraday_at) if next_intraday_at else None,
                "next_eod_at": next_eod_at,
                "next_task_at": min(next_task_candidates) if next_task_candidates else None,
                "latest_by_task": latest_by_type,
            },
            "recent_runs": runs[:10],
            "permissions": self.journal.list_provider_permissions(),
            "alerts": {
                "counts": self.journal.alert_counts(),
                "external_notifications": "disabled_dashboard_only",
            },
            "external_notifications": "disabled_dashboard_only",
            "live_collection_gated_by_permissions": True,
            "disclosure": (
                "Scheduled live collection requires explicit operator activation AND verified "
                "provider permissions. Dashboard alerts, reports and labels are research "
                "context only and never connected to strategies, PAPER or orders."
            ),
        }

    # ----------------------------------------------------------- controls
    def activate(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise ValueError("Activation payload must be a JSON object.")
        if payload.get("confirmed") is not True:
            raise ValueError(
                "Explicit operator confirmation is required: set confirmed=true to activate the scheduler."
            )
        actor = clean_label(payload.get("operator"), max_length=80, fallback="operator")
        now_iso = self._now_iso()
        current = self.journal.scheduler_state()
        if current.get("enabled") and not current.get("paused"):
            status = self.status()
            status["control"] = {"action": "activate", "changed": False, "note": "Scheduler was already active."}
            return status
        self.journal.update_scheduler_state(
            updated_at=now_iso,
            enabled=True,
            paused=False,
            activated_at=now_iso,
            activated_by=actor,
            paused_at=None,
            paused_by=None,
            pause_reason=None,
            last_error=None,
        )
        status = self.status()
        status["control"] = {
            "action": "activate",
            "changed": True,
            "confirmed": True,
            "operator": actor,
            "note": (
                "Scheduler activated. Scheduled live refresh still requires verified provider "
                "permissions; while blocked, only stored-event reports and dashboard alerts run."
            ),
        }
        return status

    def pause(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise ValueError("Pause payload must be a JSON object.")
        state = self.journal.scheduler_state()
        if not state.get("enabled"):
            raise SchedulerStateError("Scheduler is not active.")
        if state.get("paused"):
            status = self.status()
            status["control"] = {"action": "pause", "changed": False, "note": "Scheduler was already paused."}
            return status
        actor = clean_label(payload.get("operator"), max_length=80, fallback="operator")
        reason = clean_label(payload.get("reason"), max_length=200, fallback="Operator paused the scheduler.")
        now_iso = self._now_iso()
        self.journal.update_scheduler_state(
            updated_at=now_iso,
            paused=True,
            paused_at=now_iso,
            paused_by=actor,
            pause_reason=reason,
        )
        status = self.status()
        status["control"] = {"action": "pause", "changed": True, "operator": actor, "reason": reason}
        return status

    def resume(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise ValueError("Resume payload must be a JSON object.")
        state = self.journal.scheduler_state()
        if not state.get("enabled"):
            raise SchedulerStateError("Scheduler is disabled; activate it explicitly first.")
        if not state.get("paused"):
            status = self.status()
            status["control"] = {"action": "resume", "changed": False, "note": "Scheduler was not paused."}
            return status
        actor = clean_label(payload.get("operator"), max_length=80, fallback="operator")
        self.journal.update_scheduler_state(
            updated_at=self._now_iso(),
            paused=False,
            paused_at=None,
            paused_by=None,
            pause_reason=None,
        )
        status = self.status()
        status["control"] = {"action": "resume", "changed": True, "operator": actor}
        return status

    def disable(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if payload is not None and not isinstance(payload, Mapping):
            raise ValueError("Disable payload must be a JSON object.")
        payload = payload or {}
        actor = clean_label(payload.get("operator"), max_length=80, fallback="operator")
        now_iso = self._now_iso()
        state = self.journal.scheduler_state()
        self.journal.update_scheduler_state(
            updated_at=now_iso,
            enabled=False,
            paused=False,
            paused_at=None,
            paused_by=None,
            pause_reason=None,
            last_error=None,
        )
        status = self.status()
        status["control"] = {
            "action": "disable",
            "changed": bool(state.get("enabled") or state.get("paused")),
            "operator": actor,
        }
        return status

    def release_worker_lease(self) -> bool:
        with self._tick_lock:
            state = self.journal.scheduler_state()
            if state.get("worker_id") != self.worker_id:
                return False
            self.journal.release_scheduler_lease(self.worker_id, released_at=self._now_iso())
            return True

    # ----------------------------------------------------------- task execution
    def _begin_task(self, task_type: str, reference: datetime) -> str:
        state = self.journal.scheduler_state()
        if not state["enabled"] or state["paused"] or state["worker_id"] != self.worker_id:
            raise SchedulerStateError("Scheduler stopped or lost its worker lease.")
        run_id = "ns_" + secrets.token_hex(12)
        self.journal.start_scheduler_run(
            run_id=run_id,
            task_type=task_type,
            trigger="scheduler",
            started_at=iso_utc(reference),
        )
        return run_id

    def _finish_task(
        self,
        run_id: str,
        *,
        status: str,
        summary: Mapping[str, Any] | None = None,
        error: str | None = None,
        reference: datetime | None = None,
    ) -> None:
        finished = self._reference_now()
        if reference is not None and reference > finished:
            finished = reference
        self.journal.finish_scheduler_run(
            run_id,
            finished_at=iso_utc(finished),
            status=status,
            summary=summary or {},
            error=error,
        )

    def _run_refresh_task(self, reference: datetime) -> dict[str, Any]:
        run_id = self._begin_task("refresh", reference)
        try:
            result = self.service.refresh(trigger="scheduler")
        except Exception as exc:
            name = exc.__class__.__name__
            if name == "NewsCooldownError":
                retry_after = getattr(exc, "retry_after_seconds", None)
                message = clean_label(str(exc), max_length=200, fallback="cooldown")
                summary = {
                    "status": "cooldown",
                    "retry_after_seconds": retry_after,
                    "message": message,
                }
                self._finish_task(
                    run_id, status="cooldown", summary=summary, reference=reference
                )
                return {
                    "task_type": "refresh",
                    "status": "cooldown",
                    "run_id": run_id,
                    "attempted": True,
                    "provider_requests_made": False,
                    "summary": summary,
                }
            if name == "NewsConflictError":
                message = clean_label(str(exc), max_length=200, fallback="conflict")
                summary = {"status": "conflict", "message": message}
                self._finish_task(
                    run_id, status="conflict", summary=summary, reference=reference
                )
                return {
                    "task_type": "refresh",
                    "status": "conflict",
                    "run_id": run_id,
                    "attempted": True,
                    "provider_requests_made": False,
                    "summary": summary,
                }
            message = clean_label(str(exc), max_length=250) or exc.__class__.__name__
            logger.exception("Scheduled news refresh failed")
            summary = {"status": "error", "error": message}
            self._finish_task(
                run_id,
                status="error",
                summary=summary,
                error=message,
                reference=reference,
            )
            return {
                "task_type": "refresh",
                "status": "error",
                "run_id": run_id,
                "attempted": True,
                "provider_requests_made": False,
                "error": message,
                "summary": summary,
            }
        run = result.get("run") or {}
        run_status = str(run.get("status") or "ok")
        mapped_status = {
            "ok": "ok",
            "partial": "partial",
            "error": "error",
            "cooldown": "cooldown",
            "no_providers": "skipped",
        }.get(run_status, "ok")
        alert_eval = _compact_alert_evaluation(result.get("alert_evaluation"))
        summary = {
            "news_run_id": run.get("run_id"),
            "news_run_status": run_status,
            "trigger": run.get("trigger"),
            "fetched_count": int(run.get("fetched_count") or 0),
            "inserted_count": int(run.get("inserted_count") or 0),
            "updated_count": int(run.get("updated_count") or 0),
            "unchanged_count": int(run.get("unchanged_count") or 0),
            "duplicate_count": int(run.get("duplicate_count") or 0),
            "rejected_count": int(run.get("rejected_count") or 0),
            "error_count": int(run.get("error_count") or 0),
            "providers": [
                {
                    "provider_id": provider.get("provider_id"),
                    "status": provider.get("status"),
                    "item_count": int(provider.get("item_count") or 0),
                }
                for provider in (run.get("providers") or [])[:10]
            ],
            "alert_evaluation": alert_eval,
        }
        error = None
        if mapped_status == "error":
            error = clean_label(
                f"All provider refreshes failed ({int(run.get('error_count') or 0)} error(s)).",
                max_length=250,
            )
        self._finish_task(
            run_id,
            status=mapped_status,
            summary=summary,
            error=error,
            reference=reference,
        )
        return {
            "task_type": "refresh",
            "status": mapped_status,
            "run_id": run_id,
            "attempted": True,
            "provider_requests_made": run_status in ("ok", "partial", "error"),
            "refresh_ok": run_status in ("ok", "partial"),
            "alerts_evaluated": bool(alert_eval.get("evaluated")),
            "error": error,
            "summary": summary,
        }

    def _run_alerts_task(self, reference: datetime) -> dict[str, Any]:
        run_id = self._begin_task("alerts", reference)
        try:
            evaluation = self.service.alerts.evaluate(as_of=reference)
        except Exception as exc:
            message = clean_label(str(exc), max_length=250) or exc.__class__.__name__
            logger.exception("Scheduled alert evaluation failed")
            summary = {"status": "error", "error": message}
            self._finish_task(
                run_id,
                status="error",
                summary=summary,
                error=message,
                reference=reference,
            )
            return {
                "task_type": "alerts",
                "status": "error",
                "run_id": run_id,
                "error": message,
                "summary": summary,
            }
        compact = _compact_alert_evaluation(evaluation)
        summary = {"status": "ok", **compact}
        self._finish_task(run_id, status="ok", summary=summary, reference=reference)
        return {
            "task_type": "alerts",
            "status": "ok",
            "run_id": run_id,
            "summary": summary,
        }

    def _run_report_task(
        self,
        report_type: str,
        task_type: str,
        reference: datetime,
        *,
        market_open_time: str = "09:15",
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        run_id = self._begin_task(task_type, reference)
        try:
            report = self.service.reports.generate(
                report_type,
                as_of=as_of or reference,
                trigger="scheduler",
                market_open_time=market_open_time,
            )
        except Exception as exc:
            message = clean_label(str(exc), max_length=250) or exc.__class__.__name__
            logger.exception("Scheduled %s report generation failed", report_type)
            summary = {"status": "error", "report_type": report_type, "error": message}
            self._finish_task(
                run_id,
                status="error",
                summary=summary,
                error=message,
                reference=reference,
            )
            return {
                "task_type": task_type,
                "status": "error",
                "run_id": run_id,
                "error": message,
                "summary": summary,
            }
        payload = report.get("payload") or {}
        counts = payload.get("counts") or {}
        summary = {
            "status": "ok",
            "report_id": report.get("report_id"),
            "report_type": report_type,
            "session_date": report.get("session_date"),
            "as_of": report.get("as_of"),
            "trigger": report.get("trigger"),
            "title": report.get("title"),
            "event_count": int(counts.get("events") or 0),
            "symbols_matched": int(counts.get("symbols_matched") or 0),
            "html_bytes": len(str(report.get("html") or "")),
            "markdown_bytes": len(str(report.get("markdown") or "")),
        }
        self._finish_task(run_id, status="ok", summary=summary, reference=reference)
        return {
            "task_type": task_type,
            "status": "ok",
            "run_id": run_id,
            "summary": summary,
        }

    # ----------------------------------------------------------- tick
    def tick(self, *, now: datetime | str | None = None) -> dict[str, Any]:
        reference = self._reference_now(now)
        reference_iso = iso_utc(reference)
        state = self.journal.scheduler_state()
        if not state.get("enabled"):
            return {
                "generated_at": reference_iso,
                "executed": False,
                "reason": "disabled",
                "triggers_provider_requests": False,
                "state": state,
            }
        if state.get("paused"):
            return {
                "generated_at": reference_iso,
                "executed": False,
                "reason": "paused",
                "triggers_provider_requests": False,
                "state": state,
            }
        with self._tick_lock:
            lease_seconds = int(self.service.settings.scheduler_lease_seconds)
            lease_expires_iso = iso_utc(reference + timedelta(seconds=lease_seconds))
            lease = self.journal.acquire_scheduler_lease(
                self.worker_id,
                now=reference_iso,
                lease_expires_at=lease_expires_iso,
            )
            if not lease.get("acquired"):
                other = lease.get("state") or self.journal.scheduler_state()
                return {
                    "generated_at": reference_iso,
                    "executed": False,
                    "reason": lease.get("reason", "lease_held_by_another_worker"),
                    "lease_owner": other.get("worker_id"),
                    "lease_expires_at": other.get("lease_expires_at"),
                    "triggers_provider_requests": False,
                    "state": other,
                }
            # Use elapsed monotonic time so historical synthetic ticks keep
            # their supplied clock while long-running work renews its lease.
            stop = threading.Event()
            started = time.monotonic()

            def heartbeat() -> None:
                while not stop.wait(lease_seconds / 3):
                    current = reference + timedelta(seconds=time.monotonic() - started)
                    try:
                        if not self.journal.renew_scheduler_lease(
                            self.worker_id,
                            now=iso_utc(current),
                            expires_at=iso_utc(current + timedelta(seconds=lease_seconds)),
                        ):
                            return
                    except Exception:
                        logger.exception("News scheduler heartbeat failed.")

            worker = threading.Thread(target=heartbeat, name="news-lease-heartbeat", daemon=True)
            worker.start()
            try:
                return self._run_tick(reference, lease, lease_seconds, lease_expires_iso)
            finally:
                stop.set()
                worker.join()

    def _run_tick(
        self, reference: datetime, lease: Mapping[str, Any],
        lease_seconds: int, lease_expires_iso: str,
    ) -> dict[str, Any]:
        reference_iso = iso_utc(reference)
        started_wall = time.perf_counter()
        state = lease.get("state") or self.journal.scheduler_state()
        settings = self.settings()
        gate = self._permission_gate()
        gate_compact = _compact_gate(gate)
        local_now = reference.astimezone(IST)
        trading_day = self._is_trading_day(local_now.date())
        trading_day_only = bool(settings["trading_day_only"])
        tasks_run: list[dict[str, Any]] = []
        errors: list[str] = []
        summary: dict[str, Any] = {
            "local_date": local_now.date().isoformat(),
            "local_time_ist": local_now.isoformat(),
            "trading_day": trading_day,
            "trading_day_only": trading_day_only,
            "permission_gate": gate_compact,
            "tasks": tasks_run,
        }
        state_updates: dict[str, Any] = {"updated_at": reference_iso}
        refresh_attempted = False
        refresh_evaluated_alerts = False
        refresh_task: dict[str, Any] | None = None
        provider_requests_made = False

        abandoned = 0
        try:
            abandoned = self.journal.abandon_stale_scheduler_runs(
                cutoff_iso=iso_utc(reference - timedelta(seconds=max(60, lease_seconds * 2))),
                finished_at=reference_iso,
            )
        except Exception:
            logger.exception("Failed to clean stale scheduler runs")
        if abandoned:
            summary["abandoned_stale_runs"] = abandoned

        if not trading_day and trading_day_only:
            finished = self._reference_now()
            duration_ms = int((time.perf_counter() - started_wall) * 1000)
            summary["status"] = "skipped_non_trading_day"
            self.journal.update_scheduler_state(
                updated_at=iso_utc(finished),
                last_tick_at=reference_iso,
                last_tick_status="skipped_non_trading_day",
                last_tick_duration_ms=duration_ms,
                last_tick_summary=summary,
            )
            return {
                "generated_at": iso_utc(finished),
                "executed": True,
                "status": "skipped_non_trading_day",
                "tasks_run": [],
                "errors": [],
                "summary": summary,
                "permission_gate": gate_compact,
                "triggers_provider_requests": False,
                "worker_id": self.worker_id,
            }

        # ------------------------------------------------------ refresh
        refresh_due = False
        if settings["refresh_enabled"]:
            last_attempt = self._parse_stored(state.get("last_refresh_attempt_at"))
            interval = timedelta(minutes=int(settings["refresh_interval_minutes"]))
            due_at = (last_attempt + interval) if last_attempt is not None else reference
            refresh_due = due_at <= reference
            if not refresh_due:
                summary["refresh"] = {
                    "status": "not_due",
                    "next_refresh_at": iso_utc(due_at),
                }
            elif not gate["eligible"]:
                summary["refresh"] = {
                    "status": "permission_blocked",
                    "blocked_provider_ids": gate_compact["blocked_provider_ids"],
                    "reason": gate["reason"],
                    "next_action": gate["next_action"],
                }
            else:
                refresh_attempted = True
                task = self._run_refresh_task(reference)
                refresh_task = task
                tasks_run.append(task)
                provider_requests_made = bool(task.get("provider_requests_made"))
                summary["refresh"] = {
                    "status": task["status"],
                    "run_id": task.get("run_id"),
                    "attempted": True,
                }
                refresh_evaluated_alerts = bool(task.get("alerts_evaluated"))
                if task.get("error"):
                    errors.append(f"refresh: {task['error']}")
                if task["status"] == "error":
                    summary["refresh"]["error"] = task.get("error")
        else:
            summary["refresh"] = {"status": "disabled"}

        if refresh_attempted:
            state_updates["last_refresh_attempt_at"] = reference_iso

        # ------------------------------------------------------ alerts
        if settings["alerts_enabled"]:
            latest_alerts = self.journal.latest_scheduler_run("alerts")
            elapsed_alerts = self._seconds_since(latest_alerts, reference)
            alerts_interval = int(settings["alert_interval_minutes"]) * 60
            alerts_due = (
                refresh_evaluated_alerts
                or elapsed_alerts is None
                or elapsed_alerts >= alerts_interval
            )
            if not alerts_due and not refresh_evaluated_alerts:
                summary["alerts"] = {
                    "status": "not_due",
                    "last_run_at": latest_alerts.get("started_at") if latest_alerts else None,
                }
            elif refresh_evaluated_alerts:
                # Service refresh already evaluated alerts; record the scheduled
                # evaluation slot without double-incrementing alert occurrences.
                alert_summary = (
                    (refresh_task or {}).get("summary") or {}
                ).get("alert_evaluation") or {}
                alert_run_id = self._begin_task("alerts", reference)
                slot_summary = {
                    "status": "ok",
                    "trigger": "scheduler_after_refresh",
                    **alert_summary,
                }
                self._finish_task(
                    alert_run_id,
                    status="ok",
                    summary=slot_summary,
                    reference=reference,
                )
                summary["alerts"] = {
                    "status": "evaluated_with_refresh",
                    "run_id": alert_run_id,
                }
            else:
                task = self._run_alerts_task(reference)
                tasks_run.append(task)
                summary["alerts"] = {
                    "status": task["status"],
                    "run_id": task.get("run_id"),
                }
                if task.get("error"):
                    errors.append(f"alerts: {task['error']}")
        else:
            summary["alerts"] = {"status": "disabled"}

        # ------------------------------------------------------ reports
        report_results: dict[str, Any] = {}
        if not settings["generate_reports"]:
            report_results = {
                "premarket": {"status": "disabled"},
                "intraday": {"status": "disabled"},
                "eod": {"status": "disabled"},
            }
        else:
            open_time = _parse_hhmm(
                settings["market_open_time_ist"], "market_open_time_ist"
            )
            close_time = _parse_hhmm(
                settings["market_close_time_ist"], "market_close_time_ist"
            )
            premarket_time = _parse_hhmm(
                settings["premarket_time_ist"], "premarket_time_ist"
            )
            eod_time = _parse_hhmm(settings["eod_time_ist"], "eod_time_ist")
            local_time = local_now.time()
            local_date = local_now.date()

            # Premarket briefing
            if not settings["premarket_enabled"]:
                report_results["premarket"] = {"status": "disabled"}
            else:
                last_run = self.journal.latest_scheduler_run("premarket_report")
                if self._run_on_local_date(last_run, local_date) and last_run["status"] == "ok":
                    report_results["premarket"] = {
                        "status": "already_generated",
                        "run_id": last_run.get("run_id"),
                    }
                elif premarket_time <= local_time < close_time:
                    task = self._run_report_task(
                        "premarket",
                        "premarket_report",
                        reference,
                        as_of=min(reference, datetime.combine(local_date, open_time, tzinfo=IST)),
                        market_open_time=settings["market_open_time_ist"],
                    )
                    tasks_run.append(task)
                    report_results["premarket"] = {
                        "status": task["status"],
                        "run_id": task.get("run_id"),
                        "report_id": (task.get("summary") or {}).get("report_id"),
                    }
                    if task.get("error"):
                        errors.append(f"premarket_report: {task['error']}")
                else:
                    report_results["premarket"] = {
                        "status": "not_due",
                        "scheduled_time_ist": settings["premarket_time_ist"],
                    }

            # Intraday summaries
            if not settings["intraday_enabled"]:
                report_results["intraday"] = {"status": "disabled"}
            else:
                last_run = self.journal.latest_scheduler_run("intraday_report")
                interval_minutes = int(settings["intraday_interval_minutes"])
                if not (open_time <= local_time <= close_time):
                    report_results["intraday"] = {
                        "status": "outside_market_session",
                    }
                elif local_time < (
                    datetime.combine(local_date, open_time, tzinfo=IST)
                    + timedelta(minutes=interval_minutes)
                ).time():
                    report_results["intraday"] = {
                        "status": "not_due",
                        "interval_minutes": interval_minutes,
                    }
                elif (
                    self._run_on_local_date(last_run, local_date)
                    and (self._seconds_since(last_run, reference) or 0.0)
                    < interval_minutes * 60
                ):
                    report_results["intraday"] = {
                        "status": "not_due",
                        "last_run_at": last_run.get("started_at") if last_run else None,
                    }
                else:
                    task = self._run_report_task(
                        "intraday",
                        "intraday_report",
                        reference,
                        market_open_time=settings["market_open_time_ist"],
                    )
                    tasks_run.append(task)
                    report_results["intraday"] = {
                        "status": task["status"],
                        "run_id": task.get("run_id"),
                        "report_id": (task.get("summary") or {}).get("report_id"),
                    }
                    if task.get("error"):
                        errors.append(f"intraday_report: {task['error']}")

            # End-of-day report
            if not settings["eod_enabled"]:
                report_results["eod"] = {"status": "disabled"}
            else:
                last_run = self.journal.latest_scheduler_run("eod_report")
                if self._run_on_local_date(last_run, local_date) and last_run["status"] == "ok":
                    report_results["eod"] = {
                        "status": "already_generated",
                        "run_id": last_run.get("run_id"),
                    }
                elif local_time >= eod_time:
                    task = self._run_report_task(
                        "eod",
                        "eod_report",
                        reference,
                        market_open_time=settings["market_open_time_ist"],
                    )
                    tasks_run.append(task)
                    report_results["eod"] = {
                        "status": task["status"],
                        "run_id": task.get("run_id"),
                        "report_id": (task.get("summary") or {}).get("report_id"),
                    }
                    if task.get("error"):
                        errors.append(f"eod_report: {task['error']}")
                else:
                    report_results["eod"] = {
                        "status": "not_due",
                        "scheduled_time_ist": settings["eod_time_ist"],
                    }
        summary["reports"] = report_results

        # ------------------------------------------------------ pruning
        cutoff = reference - timedelta(days=int(settings["audit_retention_days"]))
        cutoff_iso = iso_utc(cutoff)
        pruned = {"scheduler_runs": 0, "alerts": 0, "reports": 0}
        try:
            pruned["scheduler_runs"] = self.journal.prune_scheduler_runs(
                cutoff_iso=cutoff_iso
            )
            pruned["alerts"] = self.journal.prune_alerts(cutoff_iso=cutoff_iso)
            pruned["reports"] = self.journal.prune_reports(cutoff_iso=cutoff_iso)
        except Exception:
            logger.exception("Scheduled auxiliary news pruning failed")
        summary["pruned"] = pruned

        finished = self._reference_now()
        duration_ms = int((time.perf_counter() - started_wall) * 1000)
        if errors:
            non_error = any(task.get("status") != "error" for task in tasks_run)
            tick_status = "partial" if non_error else "error"
            last_error = clean_label("; ".join(errors), max_length=500)
        elif tasks_run:
            tick_status = "ok"
            last_error = None
        elif refresh_due and settings["refresh_enabled"] and not gate["eligible"]:
            tick_status = "permission_blocked"
            last_error = None
        else:
            tick_status = "idle"
            last_error = None
        summary["status"] = tick_status
        summary["duration_ms"] = duration_ms
        state_updates.update({
            "last_tick_at": reference_iso,
            "last_tick_status": tick_status,
            "last_tick_duration_ms": duration_ms,
            "last_tick_summary": summary,
            "last_error": last_error,
            "updated_at": iso_utc(finished),
        })
        self.journal.update_scheduler_state(**state_updates)
        return {
            "generated_at": iso_utc(finished),
            "executed": True,
            "status": tick_status,
            "tasks_run": tasks_run,
            "errors": errors,
            "summary": summary,
            "permission_gate": gate_compact,
            "triggers_provider_requests": bool(provider_requests_made),
            "refresh_attempted": bool(refresh_attempted),
            "worker_id": self.worker_id,
            "lease_expires_at": lease_expires_iso,
        }
