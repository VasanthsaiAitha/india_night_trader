"""Offline tests for provider permission gating and the persistent news scheduler."""

from __future__ import annotations

import tempfile
import threading
import time
from dataclasses import replace
from unittest.mock import patch
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from backend.core.market_time import IST, UTC
from backend.news.config import NewsSettings
from backend.news.permissions import (
    BUILTIN_PERMISSION_IDS,
    collection_gate,
    permission_for,
    permission_lookup_from_records,
    provider_permission_records,
)
from backend.news.scheduler import (
    DEFAULT_SCHEDULER_SETTINGS,
    SchedulerStateError,
    validate_scheduler_settings,
)
from backend.news.service import NewsService
from backend.persistence.news_journal import NewsJournal
from tests.news_helpers import BASE_NOW, FakeFetcher, MutableClock, fetch_result, make_item


def ist(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=IST).astimezone(UTC)


def allow_lookup(*provider_ids: str):
    return permission_lookup_from_records([
        {
            "provider_id": provider_id,
            "name": provider_id,
            "status": "verified_test_fixture",
            "automated_collection": "verified",
            "scheduled_archival": "verified",
            "live_collection_allowed": True,
            "next_action": "",
        }
        for provider_id in provider_ids
    ])


class NewsAutomationTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db_path = self.root / "news" / "news.sqlite3"
        self.journal = NewsJournal(self.db_path)

    def make_service(
        self,
        *,
        providers=("et_markets",),
        clock=None,
        fetcher=None,
        cooldown=0,
        permission_lookup=None,
        journal=None,
    ):
        clock = clock or MutableClock()
        settings = NewsSettings(
            db_path=self.db_path,
            enabled_provider_ids=tuple(providers),
            refresh_cooldown_seconds=cooldown,
            scheduler_poll_seconds=30,
            scheduler_lease_seconds=120,
        )
        service = NewsService(
            journal or self.journal,
            settings,
            fetcher=fetcher or FakeFetcher(),
            now_fn=clock,
            permission_lookup=permission_lookup,
        )
        return service, clock


class ProviderPermissionTests(NewsAutomationTestCase):
    def test_matrix_is_conservative_and_explicit(self):
        records = provider_permission_records()
        self.assertEqual(len(records), 8)
        by_id = {record["provider_id"]: record for record in records}
        for builtin in BUILTIN_PERMISSION_IDS:
            self.assertIn(builtin, by_id)
            self.assertFalse(by_id[builtin]["live_collection_allowed"])
            self.assertTrue(by_id[builtin]["notes"])
            self.assertTrue(by_id[builtin]["next_action"])
            self.assertTrue(by_id[builtin]["checked_at"])
        self.assertTrue(all(not record["live_collection_allowed"] for record in records))
        self.assertEqual(by_id["sebi_press"]["status"], "permission_required")
        self.assertEqual(by_id["company_ir"]["status"], "per_issuer_permission_required")

        gate = collection_gate(("et_markets", "mint_markets"))
        self.assertFalse(gate["eligible"])
        self.assertEqual(
            [item["provider_id"] for item in gate["blocked_providers"]],
            ["et_markets", "mint_markets"],
        )
        self.assertIn("permission is unverified", gate["reason"])

        empty_gate = collection_gate(())
        self.assertFalse(empty_gate["eligible"])
        self.assertIn("No public providers", empty_gate["reason"])

        unknown = permission_for("not_registered")
        self.assertFalse(unknown["live_collection_allowed"])
        self.assertEqual(unknown["status"], "unverified")

        allowed = collection_gate(
            ("et_markets",),
            lookup=permission_lookup_from_records([
                {"provider_id": "et_markets", "name": "ET", "status": "verified",
                 "live_collection_allowed": True},
            ]),
        )
        self.assertTrue(allowed["eligible"])
        self.assertEqual(allowed["allowed_provider_ids"], ["et_markets"])

        partial = collection_gate(
            ("et_markets", "mint_markets"),
            lookup=permission_lookup_from_records([
                {"provider_id": "et_markets", "name": "ET", "status": "verified",
                 "live_collection_allowed": True},
            ]),
        )
        self.assertFalse(partial["eligible"])
        self.assertEqual(partial["allowed_provider_ids"], ["et_markets"])
        self.assertEqual(
            [item["provider_id"] for item in partial["blocked_providers"]], ["mint_markets"]
        )

    def test_service_mirrors_permissions_and_never_waives_the_gate(self):
        service, _clock = self.make_service(
            providers=("et_markets",),
            permission_lookup=allow_lookup("et_markets"),
        )
        mirrored = service.journal.list_provider_permissions()
        self.assertEqual(len(mirrored), 8)
        self.assertTrue(all(not row["live_collection_allowed"] for row in mirrored))
        persisted_et = next(row for row in mirrored if row["provider_id"] == "et_markets")
        self.assertEqual(persisted_et["status"], "unverified_for_automation")
        payload = service.permissions()
        self.assertTrue(payload["read_only"])
        self.assertFalse(payload["triggers_provider_requests"])
        # The internal lookup only affects the scheduler collection gate for
        # explicit synthetic fixtures; the persisted matrix stays conservative.
        self.assertTrue(payload["collection_gate"]["eligible"])
        self.assertEqual(payload["verified_live_collection_provider_ids"], [])
        self.assertEqual(payload["builtin_provider_ids"], list(BUILTIN_PERMISSION_IDS))


class SchedulerControlTests(NewsAutomationTestCase):
    def test_disabled_by_default_and_activation_requires_explicit_confirmation(self):
        fetcher = FakeFetcher({"et_markets": fetch_result([make_item()])})
        service, clock = self.make_service(
            providers=("et_markets",), fetcher=fetcher, clock=MutableClock(ist(2026, 12, 29, 9, 0))
        )
        status = service.scheduler_status()
        self.assertFalse(status["enabled"])
        self.assertFalse(status["paused"])
        self.assertFalse(status["active"])
        self.assertEqual(status["health"], "disabled")
        self.assertTrue(status["read_only"])
        self.assertFalse(status["triggers_provider_requests"])
        self.assertFalse(status["live_collection"]["eligible"])
        self.assertEqual(status["live_collection"]["status"], "blocked_permission_unverified")
        self.assertEqual(status["schedule"]["timezone"], "Asia/Kolkata (IST)")
        self.assertEqual(status["schedule"]["local_date"], "2026-12-29")
        self.assertTrue(status["schedule"]["trading_day_today"])
        self.assertEqual(len(status["permissions"]), 8)

        # A tick while disabled is a no-op and never contacts providers or writes runs.
        tick = service.scheduler_tick()
        self.assertFalse(tick["executed"])
        self.assertEqual(tick["reason"], "disabled")
        self.assertFalse(tick["triggers_provider_requests"])
        self.assertEqual(fetcher.calls, [])
        self.assertEqual(service.journal.list_scheduler_runs(), [])

        with self.assertRaises(ValueError):
            service.scheduler_activate({})
        with self.assertRaises(ValueError):
            service.scheduler_activate({"confirmed": False})
        with self.assertRaises(ValueError):
            service.scheduler_activate({"confirmed": "true"})
        with self.assertRaises(SchedulerStateError):
            service.scheduler_pause({"operator": "alice"})
        with self.assertRaises(SchedulerStateError):
            service.scheduler_resume({"operator": "alice"})

        activated = service.scheduler_activate({"confirmed": True, "operator": "alice"})
        self.assertTrue(activated["enabled"])
        self.assertTrue(activated["active"])
        self.assertEqual(activated["state"]["activated_by"], "alice")
        self.assertTrue(activated["control"]["changed"])
        self.assertEqual(fetcher.calls, [])

        paused = service.scheduler_pause({"operator": "alice", "reason": "maintenance"})
        self.assertTrue(paused["paused"])
        self.assertFalse(paused["active"])
        self.assertEqual(paused["health"], "paused")
        self.assertEqual(paused["state"]["pause_reason"], "maintenance")
        paused_tick = service.scheduler_tick()
        self.assertFalse(paused_tick["executed"])
        self.assertEqual(paused_tick["reason"], "paused")

        resumed = service.scheduler_resume({"operator": "bob"})
        self.assertFalse(resumed["paused"])
        self.assertTrue(resumed["active"])
        self.assertEqual(resumed["state"]["paused_by"], None)

        disabled = service.scheduler_disable({"operator": "bob"})
        self.assertFalse(disabled["enabled"])
        self.assertFalse(disabled["active"])
        self.assertTrue(disabled["control"]["changed"])
        self.assertEqual(fetcher.calls, [])

        # State persists across service instances on the same journal path.
        service.scheduler_activate({"confirmed": True, "operator": "alice"})
        reopened_clock = MutableClock(ist(2026, 12, 29, 9, 5))
        reopened, _ = self.make_service(
            providers=("et_markets",), clock=reopened_clock, journal=NewsJournal(self.db_path)
        )
        reopened_status = reopened.scheduler_status()
        self.assertTrue(reopened_status["enabled"])
        self.assertTrue(reopened_status["active"])
        self.assertEqual(reopened_status["state"]["activated_by"], "alice")

    def test_settings_validation_and_persistence(self):
        service, _clock = self.make_service(providers=())
        defaults = validate_scheduler_settings(None)
        self.assertEqual(defaults, DEFAULT_SCHEDULER_SETTINGS)
        self.assertTrue(defaults["trading_day_only"])

        invalid_payloads = [
            {"unknown_key": 1},
            {"refresh_enabled": "yes"},
            {"refresh_interval_minutes": 1},
            {"refresh_interval_minutes": 999},
            {"refresh_interval_minutes": True},
            {"premarket_time_ist": "8:30"},
            {"premarket_time_ist": "25:00"},
            {"premarket_time_ist": "09:30"},  # after market open 09:15
            {"eod_time_ist": "15:00"},  # before market close 15:30
            {"market_open_time_ist": "15:30"},
            {"intraday_interval_minutes": 500},
            {"intraday_interval_minutes": 15, "market_open_time_ist": "09:15",
             "market_close_time_ist": "09:25"},
            {"audit_retention_days": 1},
            {"watched_symbols": ["RELIANCE"]},  # alert-only field, not scheduler setting
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    service.scheduler_update_settings(payload)
        self.assertEqual(service.journal.scheduler_settings(), {})

        updated = service.scheduler_update_settings({
            "refresh_interval_minutes": 30,
            "premarket_time_ist": "08:15",
            "eod_time_ist": "16:00",
            "intraday_interval_minutes": 30,
            "trading_day_only": False,
            "premarket_enabled": False,
            "audit_retention_days": 30,
        })
        self.assertEqual(updated["settings"]["refresh_interval_minutes"], 30)
        self.assertEqual(updated["settings"]["premarket_time_ist"], "08:15")
        self.assertEqual(updated["settings"]["eod_time_ist"], "16:00")
        self.assertFalse(updated["settings"]["trading_day_only"])
        self.assertFalse(updated["settings"]["premarket_enabled"])
        self.assertEqual(updated["settings"]["audit_retention_days"], 30)
        self.assertEqual(service.scheduler_status()["settings"]["refresh_interval_minutes"], 30)
        self.assertEqual(
            service.journal.scheduler_settings()["refresh_interval_minutes"], 30
        )
        # Partial update keeps prior values.
        partial = service.scheduler_update_settings({"alerts_enabled": False})
        self.assertEqual(partial["settings"]["refresh_interval_minutes"], 30)
        self.assertFalse(partial["settings"]["alerts_enabled"])


class SchedulerExecutionTests(NewsAutomationTestCase):
    def test_unverified_permissions_block_refresh_but_allow_stored_reports_and_alerts(self):
        fetcher = FakeFetcher({"et_markets": fetch_result([make_item()])})
        clock = MutableClock(ist(2026, 12, 29, 8, 35))
        service, _ = self.make_service(
            providers=("et_markets",), fetcher=fetcher, clock=clock
        )
        service.scheduler_activate({"confirmed": True, "operator": "alice"})

        tick = service.scheduler_tick()
        self.assertTrue(tick["executed"])
        self.assertFalse(tick["triggers_provider_requests"])
        self.assertFalse(tick["refresh_attempted"])
        self.assertEqual(fetcher.calls, [])
        self.assertEqual(tick["summary"]["refresh"]["status"], "permission_blocked")
        self.assertEqual(
            tick["summary"]["refresh"]["blocked_provider_ids"], ["et_markets"]
        )
        self.assertEqual(tick["permission_gate"]["eligible"], False)
        self.assertEqual(tick["status"], "ok")
        task_types = [task["task_type"] for task in tick["tasks_run"]]
        self.assertIn("premarket_report", task_types)
        self.assertNotIn("refresh", task_types)

        # Premarket report was generated from stored (empty) events, alerts ran once.
        reports = service.list_reports()
        self.assertEqual(reports["count"], 1)
        report = service.get_report(reports["reports"][0]["report_id"])
        self.assertEqual(report["report_type"], "premarket")
        self.assertEqual(report["trigger"], "scheduler")
        self.assertTrue(report["payload"]["look_ahead_safe"])
        self.assertFalse(report["payload"]["triggers_provider_requests"])
        self.assertEqual(report["payload"]["counts"]["events"], 0)
        runs = {run["task_type"]: run for run in service.journal.list_scheduler_runs()}
        self.assertIn("premarket_report", runs)
        self.assertIn("alerts", runs)

        # Next tick one minute later does not duplicate reports or run alerts early.
        clock.advance(minutes=1)
        tick2 = service.scheduler_tick()
        self.assertEqual(tick2["summary"]["refresh"]["status"], "permission_blocked")
        self.assertEqual(tick2["summary"]["reports"]["premarket"]["status"], "already_generated")
        self.assertEqual(tick2["summary"]["alerts"]["status"], "not_due")
        self.assertEqual(tick2["tasks_run"], [])
        self.assertEqual(tick2["status"], "permission_blocked")
        self.assertEqual(service.list_reports()["count"], 1)
        self.assertEqual(len(service.journal.list_scheduler_runs()), 2)
        self.assertEqual(fetcher.calls, [])

        status = service.scheduler_status()
        self.assertEqual(status["live_collection"]["status"], "blocked_permission_unverified")
        self.assertEqual(status["schedule"]["latest_by_task"]["premarket_report"]["status"], "ok")
        self.assertEqual(status["worker"]["health"], "active")
        self.assertTrue(status["worker"]["owned_by_this_worker"])
        self.assertIsNotNone(status["worker"]["heartbeat_at"])
        self.assertEqual(status["external_notifications"], "disabled_dashboard_only")

    def test_verified_permission_runs_refresh_respects_interval_and_handles_cooldown(self):
        creation = ist(2026, 12, 29, 9, 0) - timedelta(minutes=30)
        item = make_item(
            external_id="et-verified",
            url="https://example.com/verified",
            title="Reliance Industries shares jump 5% after strong Q3 results",
            summary="Net profit rises 12%.",
            published_at=creation,
        )
        fetcher = FakeFetcher({"et_markets": fetch_result([item])})
        clock = MutableClock(ist(2026, 12, 29, 9, 20))
        service, _ = self.make_service(
            providers=("et_markets",),
            fetcher=fetcher,
            cooldown=120,
            clock=clock,
            permission_lookup=allow_lookup("et_markets"),
        )
        status = service.scheduler_status()
        self.assertTrue(status["live_collection"]["eligible"])
        self.assertEqual(status["live_collection"]["status"], "eligible")
        service.alerts.update_preferences({
            "min_materiality": 0.0,
            "min_impact_score": 1.0,
            "high_severity_impact_score": 50.0,
        })
        service.scheduler_activate({"confirmed": True, "operator": "alice"})
        service.scheduler_update_settings({"refresh_interval_minutes": 5})

        tick = service.scheduler_tick()
        self.assertTrue(tick["executed"])
        self.assertTrue(tick["triggers_provider_requests"])
        self.assertTrue(tick["refresh_attempted"])
        self.assertEqual(len(fetcher.calls), 1)
        self.assertEqual(tick["summary"]["refresh"]["status"], "ok")
        task_types = [task["task_type"] for task in tick["tasks_run"]]
        self.assertIn("refresh", task_types)
        self.assertIn("premarket_report", task_types)
        premarket = service.latest_report(report_type="premarket")
        self.assertEqual(premarket["as_of"], ist(2026, 12, 29, 9, 15).isoformat())
        self.assertEqual(premarket["payload"]["counts"]["events"], 0)
        self.assertEqual(tick["summary"]["alerts"]["status"], "evaluated_with_refresh")
        # Refresh evaluated alerts through the service and the scheduler recorded
        # an alerts run slot without double-counting occurrences.
        alerts = service.list_alerts()["alerts"]
        self.assertTrue(alerts)
        self.assertEqual(alerts[0]["occurrence_count"], 1)
        alert_runs = service.journal.list_scheduler_runs(task_type="alerts")
        self.assertEqual(len(alert_runs), 1)
        self.assertEqual(alert_runs[0]["summary"]["created_count"], 1)

        # One minute later: interval not due, no provider request.
        clock.advance(minutes=1)
        tick2 = service.scheduler_tick()
        self.assertEqual(tick2["summary"]["refresh"]["status"], "not_due")
        self.assertEqual(len(fetcher.calls), 1)
        self.assertEqual(tick2["status"], "idle")

        # After the 5 minute interval, refresh runs again (provider min interval
        # is 300 seconds so it is fetchable again).
        clock.advance(minutes=4, seconds=5)
        tick3 = service.scheduler_tick()
        self.assertEqual(tick3["summary"]["refresh"]["status"], "ok")
        self.assertEqual(len(fetcher.calls), 2)
        self.assertEqual(tick3["status"], "ok")

        # Trigger a manual refresh just before the next scheduler due time so the
        # service-level global cooldown rejects the scheduled refresh.
        clock.advance(minutes=5)
        manual = service.refresh()
        self.assertEqual(manual["run"]["status"], "ok")
        self.assertEqual(len(fetcher.calls), 3)
        clock.advance(seconds=30)
        tick4 = service.scheduler_tick()
        self.assertEqual(tick4["summary"]["refresh"]["status"], "cooldown")
        self.assertTrue(tick4["refresh_attempted"])
        self.assertFalse(tick4["triggers_provider_requests"])
        self.assertEqual(len(fetcher.calls), 3)
        cooldown_run = service.journal.latest_scheduler_run("refresh")
        self.assertEqual(cooldown_run["status"], "cooldown")
        self.assertGreater(cooldown_run["summary"]["retry_after_seconds"], 0)

    def test_trading_day_gating_skips_weekends(self):
        fetcher = FakeFetcher({"et_markets": fetch_result([])})
        clock = MutableClock(ist(2026, 12, 26, 10, 30))  # Saturday
        service, _ = self.make_service(
            providers=("et_markets",),
            fetcher=fetcher,
            clock=clock,
            permission_lookup=allow_lookup("et_markets"),
        )
        service.scheduler_activate({"confirmed": True, "operator": "alice"})
        tick = service.scheduler_tick()
        self.assertTrue(tick["executed"])
        self.assertEqual(tick["status"], "skipped_non_trading_day")
        self.assertEqual(tick["tasks_run"], [])
        self.assertFalse(tick["triggers_provider_requests"])
        self.assertEqual(fetcher.calls, [])
        self.assertEqual(service.list_reports()["count"], 0)
        self.assertEqual(service.journal.list_scheduler_runs(), [])
        state = service.scheduler_status()["state"]
        self.assertEqual(state["last_tick_status"], "skipped_non_trading_day")
        self.assertEqual(state["last_tick_summary"]["trading_day"], False)

        # Next trading day runs normally (and premarket report is due at 08:31).
        clock.now = ist(2026, 12, 28, 8, 31)
        tick2 = service.scheduler_tick()
        self.assertTrue(tick2["executed"])
        self.assertNotEqual(tick2["status"], "skipped_non_trading_day")
        self.assertEqual(tick2["summary"]["trading_day"], True)
        self.assertGreaterEqual(len(fetcher.calls), 1)
        self.assertEqual(service.list_reports()["count"], 1)

    def test_report_schedule_generates_premarket_intraday_and_eod_reports(self):
        clock = MutableClock(ist(2026, 12, 29, 8, 30))
        service, _ = self.make_service(providers=(), clock=clock)
        service.scheduler_update_settings({
            "premarket_time_ist": "08:30",
            "market_open_time_ist": "09:15",
            "market_close_time_ist": "15:30",
            "eod_time_ist": "15:45",
            "intraday_interval_minutes": 60,
            "refresh_enabled": False,
            "alerts_enabled": False,
        })
        service.scheduler_activate({"confirmed": True, "operator": "alice"})

        premarket = service.scheduler_tick()
        self.assertTrue(premarket["executed"])
        self.assertEqual(premarket["summary"]["reports"]["premarket"]["status"], "ok")
        self.assertEqual(premarket["summary"]["reports"]["intraday"]["status"], "outside_market_session")
        self.assertEqual(premarket["summary"]["reports"]["eod"]["status"], "not_due")
        report = service.latest_report(report_type="premarket")
        self.assertEqual(report["session_date"], "2026-12-29")
        self.assertEqual(report["report_type"], "premarket")

        # Before the first intraday slot (market open + 60m = 10:15).
        clock.now = ist(2026, 12, 29, 10, 14)
        before_intraday = service.scheduler_tick()
        self.assertEqual(before_intraday["summary"]["reports"]["intraday"]["status"], "not_due")
        self.assertEqual(before_intraday["summary"]["reports"]["premarket"]["status"], "already_generated")

        clock.now = ist(2026, 12, 29, 10, 15)
        intraday = service.scheduler_tick()
        self.assertEqual(intraday["summary"]["reports"]["intraday"]["status"], "ok")
        intraday_report = service.latest_report(report_type="intraday")
        self.assertEqual(intraday_report["report_type"], "intraday")
        self.assertEqual(intraday_report["trigger"], "scheduler")

        clock.now = ist(2026, 12, 29, 10, 20)
        not_due = service.scheduler_tick()
        self.assertEqual(not_due["summary"]["reports"]["intraday"]["status"], "not_due")

        clock.now = ist(2026, 12, 29, 15, 45)
        eod = service.scheduler_tick()
        self.assertEqual(eod["summary"]["reports"]["eod"]["status"], "ok")
        self.assertEqual(eod["summary"]["reports"]["intraday"]["status"], "outside_market_session")
        eod_report = service.latest_report(report_type="eod")
        self.assertEqual(eod_report["report_type"], "eod")
        self.assertEqual(service.list_reports()["count"], 3)
        status = service.scheduler_status()
        self.assertEqual(status["schedule"]["trading_day_only"], True)

    def test_single_worker_lease_heartbeat_and_stale_takeover(self):
        clock = MutableClock(ist(2026, 12, 29, 8, 0))
        service_a, _ = self.make_service(providers=(), clock=clock)
        service_a.scheduler_update_settings({"alerts_enabled": False, "generate_reports": False})
        service_a.scheduler.worker_id = "worker-a"
        service_a.scheduler_activate({"confirmed": True, "operator": "alice"})
        first = service_a.scheduler_tick()
        self.assertTrue(first["executed"])
        self.assertEqual(first["worker_id"], "worker-a")
        state = service_a.scheduler_state() if hasattr(service_a, "scheduler_state") else service_a.journal.scheduler_state()
        self.assertEqual(state["worker_id"], "worker-a")
        self.assertEqual(state["heartbeat_at"], ist(2026, 12, 29, 8, 0).isoformat())
        self.assertEqual(state["lease_expires_at"], (ist(2026, 12, 29, 8, 0) + timedelta(seconds=120)).isoformat())

        service_b, _ = self.make_service(
            providers=(), clock=clock, journal=NewsJournal(self.db_path)
        )
        service_b.scheduler.worker_id = "worker-b"
        blocked = service_b.scheduler_tick()
        self.assertFalse(blocked["executed"])
        self.assertEqual(blocked["reason"], "lease_held_by_another_worker")
        self.assertEqual(blocked["lease_owner"], "worker-a")
        self.assertEqual(service_b.journal.scheduler_state()["worker_id"], "worker-a")

        # Lease expiry allows stale-lease takeover by another worker.
        clock.advance(seconds=121)
        takeover = service_b.scheduler_tick()
        self.assertTrue(takeover["executed"])
        self.assertEqual(takeover["worker_id"], "worker-b")
        self.assertEqual(service_b.journal.scheduler_state()["worker_id"], "worker-b")

        # Original worker cannot execute while the new lease is active.
        stale_worker = service_a.scheduler_tick()
        self.assertFalse(stale_worker["executed"])
        self.assertEqual(stale_worker["reason"], "lease_held_by_another_worker")
        self.assertEqual(stale_worker["lease_owner"], "worker-b")

        # Pausing preserves the lease while work might still be in flight.
        self.assertFalse(service_a.scheduler.release_worker_lease())
        self.assertEqual(service_b.journal.scheduler_state()["worker_id"], "worker-b")
        paused = service_b.scheduler_pause({"operator": "bob"})
        self.assertTrue(paused["paused"])
        self.assertEqual(service_b.journal.scheduler_state()["worker_id"], "worker-b")

        # A graceful worker release clears the lease after disable.
        resumed = service_b.scheduler_resume({"operator": "bob"})
        self.assertTrue(resumed["active"])
        service_b.scheduler_tick()
        self.assertEqual(service_b.journal.scheduler_state()["worker_id"], "worker-b")
        service_b.scheduler_disable({"operator": "bob"})
        self.assertTrue(service_b.scheduler.release_worker_lease())
        self.assertIsNone(service_b.journal.scheduler_state()["worker_id"])

    def test_heartbeat_prevents_takeover_during_long_tick(self):
        service, clock = self.make_service(providers=())
        other, _ = self.make_service(providers=(), clock=clock, journal=NewsJournal(self.db_path))
        service.settings = replace(service.settings, scheduler_lease_seconds=1)
        service.scheduler_activate({"confirmed": True})
        entered = threading.Event()
        finish = threading.Event()

        def slow_tick(*args):
            entered.set()
            finish.wait(5)

        with patch.object(service.scheduler, "_run_tick", side_effect=slow_tick):
            worker = threading.Thread(target=service.scheduler_tick)
            worker.start()
            try:
                self.assertTrue(entered.wait(3))
                started = time.monotonic()
                heartbeat = service.journal.scheduler_state()["heartbeat_at"]
                while time.monotonic() - started < 3:
                    if service.journal.scheduler_state()["heartbeat_at"] != heartbeat:
                        break
                    time.sleep(0.025)
                else:
                    self.fail("Lease heartbeat was not renewed during the tick")
                service.scheduler_pause({})
                service.scheduler_resume({})
                self.assertEqual(
                    other.scheduler.tick(now=clock() + timedelta(seconds=1))["reason"],
                    "lease_held_by_another_worker",
                )
            finally:
                finish.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())

    def test_scheduler_tick_respects_non_trading_day_when_option_disabled(self):
        clock = MutableClock(ist(2026, 12, 26, 10, 30))  # Saturday
        service, _ = self.make_service(providers=(), clock=clock)
        service.scheduler_update_settings({
            "trading_day_only": False,
            "refresh_enabled": False,
            "alerts_enabled": False,
            "generate_reports": False,
        })
        service.scheduler_activate({"confirmed": True, "operator": "alice"})
        tick = service.scheduler_tick()
        self.assertTrue(tick["executed"])
        self.assertNotEqual(tick["status"], "skipped_non_trading_day")
        self.assertEqual(tick["summary"]["trading_day"], False)
        self.assertEqual(tick["status"], "idle")


if __name__ == "__main__":
    unittest.main()
