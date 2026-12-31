"""Loopback-only dashboard services for supervised broker sessions and paper configuration."""

import json
import logging
import sqlite3
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import re
from threading import Lock

from backend.brokers.kotak.client import LiveCheckError, amount
from backend.brokers.kotak.session import KotakSession
from backend.core.market_time import CalendarError, IST, UTC, current_trading_date, NSE_CALENDAR
from backend.risk.funding import verified_cash, reconcile_verified_cash
from backend.risk.policy import Mode, Policy, SessionConfig, BrokerEligibility
from backend.execution.live.engine import SupervisedExecution
from backend.brokers.kotak.auth import authenticate
from backend.core.file_io import atomic_write
from backend.execution.paper.engine import validate_config
from backend.execution.paper.session import PaperSession, SessionConflict
from backend.execution.paper.strategy_bridge import strategy_enabled, validate_strategy_config
from backend.execution.paper.controller import StrategyPaperSessionController


PAPER_CONFIG_FIELDS = {
    "mode", "currency", "data_label", "starting_cash_inr", "max_position_inr", "risk_per_entry_inr",
    "daily_loss_inr", "max_entries_per_day", "max_quote_age_seconds", "max_spread_bps", "fee_bps",
    "fixed_fee_inr", "slippage_bps", "sessions", "rules", "strategy", "recording",
}


class DashboardKotak:
    def __init__(self, journal, policy_path, *, login=authenticate, now=lambda: datetime.now(IST)):
        self.journal, self.policy_path, self.login, self.now = journal, policy_path, login, now
        self._lock = Lock()
        self._session = None
        self._paper_tokens = None
        self.review = None
        self.sync_failed = False
        self.last_alert = None
        self.last_warning_at = None

    def _policy(self):
        if not self.policy_path.is_file():
            raise LiveCheckError("The local Kotak instrument policy has not been configured.")
        policy = Policy.from_file(self.policy_path)
        policy.validate()
        return policy

    def sign_in(self, totp):
        if not self._lock.acquire(blocking=False):
            raise LiveCheckError("Another Kotak request is in progress.")
        try:
            self.review = None
            policy = self._policy()
            if self._session is None:
                session = KotakSession(self.journal, policy, self.login)
                session.__enter__()
                self._session = session
            self._session.connect(auth=lambda: self.login(totp=totp), prompt=False)
            return self._refresh(policy)
        finally:
            self._lock.release()

    def close(self):
        with self._lock:
            self.review = None
            if self._session is not None:
                session, self._session = self._session, None
                self._paper_tokens = None
                session.__exit__(None, None, None)

    def _execution(self, policy):
        if self._session is None:
            raise LiveCheckError("Sign in to Kotak before continuing.")
        return SupervisedExecution(self._session.connect(prompt=False), self.journal, policy, mode=Mode.LIVE_TEST, now=self.now)

    def _refresh(self, policy):
        execution = self._execution(policy)
        execution.refresh()
        execution.funds()
        self.sync_failed = False
        self._session.mark_reconciled()
        return self.status()

    def refresh(self):
        with self._lock:
            return self._refresh(self._policy())

    def monitor(self):
        # Only the dashboard session owner polls. The terminal manages its own sync.
        from backend.risk.policy import mis_risk

        with self._lock:
            if self._session is not None:
                try:
                    engine = self._execution(self._policy())
                    engine.refresh()
                    self.sync_failed = False
                except Exception:
                    self.sync_failed = True
            view = self.journal.view()
            if self._session and not self.sync_failed:
                last = getattr(self, "_funds_poll", None)
                if last is None or (self.now() - last).total_seconds() >= 60:
                    self._funds_poll = self.now()
                    try:
                        engine.funds()
                    except Exception:
                        logging.getLogger("dashboard_backend").warning("Funds unavailable. Keep entries blocked.")
            risk = mis_risk(view, self.now())
            if risk["level"] != "clear" and (self.sync_failed or self._session is None):
                risk = dict(risk, level="urgent", message="MIS sync unavailable. Check Kotak and resolve exposure now.")
            alert = (risk["level"], risk["message"])
            repeat = self.last_warning_at is None or (self.now() - self.last_warning_at).total_seconds() >= 60
            if risk["level"] in ("exit", "urgent") and (alert != self.last_alert or repeat):
                logging.getLogger("dashboard_backend").error("MIS attention required. %s", risk["message"])
                self.last_warning_at = self.now()
            self.last_alert = alert

    def quote(self):
        with self._lock:
            policy = self._policy()
            engine = self._execution(policy)
            engine.broker.verify_instrument(policy.symbol, policy.token, policy.tick)
            return {"symbol": policy.symbol, **engine.fresh_quote()}

    def historical_candles(self, token, interval, start, end):
        with self._lock:
            if self._session is None:
                raise LiveCheckError("Sign in to Kotak before fetching history.")
            with self.journal.connect() as db:
                previous = self.journal.setting(db, "historical_cooldown", {})
            if previous.get("retry_at") and datetime.fromisoformat(previous["retry_at"]) > self.now():
                self._historical_attempt = {**previous, "deferred": True}
                raise LiveCheckError("Broker rate limit. Historical cooldown is still active.")
            gateway = self._session.connect(prompt=False)
            self._historical_attempt = None
            try:
                return gateway._request("historical_data", neosymbol=f"nse_cm|{token}",
                                        interval=interval, from_date=start.isoformat(),
                                        to_date=end.isoformat())
            finally:
                diagnostic = getattr(self._session, "historical_diagnostic", None)
                if diagnostic:
                    self._historical_attempt = {**diagnostic, "interval": interval}
                    if diagnostic.get("cooldown_seconds"):
                        self._historical_attempt["retry_at"] = (
                            self.now() + timedelta(seconds=diagnostic["cooldown_seconds"])
                        ).isoformat()
                        with self.journal.connect() as db:
                            self.journal.save(db, "historical_cooldown", self._historical_attempt)

    def historical_attempt(self):
        return getattr(self, "_historical_attempt", None)

    def daily_history_diagnostic(self, token, symbol, start, end):
        return self.history_diagnostic(token, symbol, start, end, "D")

    def history_diagnostic(self, token, symbol, start, end, interval):
        """Request one daily or one-minute series and reconcile stored values.

        Returns a dict with:
        - http_status: the HTTP response code
        - interval_requested: "D" or "1min"
        - interval_echoed: what the broker returned in the interval field
        - status: the top-level status field from the response
        - candle_count: number of candles in data.candles (or -1)
        - validation_result: "pass", "fail", or "skip"
        - validation_error: the exact error message if validation failed
        - raw_response_keys: sorted list of top-level response keys
        - data_type: type of the data field
        - stored: number of candles actually stored (0 if validation failed)
        - rate_limited: whether the request was deferred by cooldown
        - retry_after: any Retry-After value from the broker
        - broker_codes: any broker error codes captured

        Preserves the existing rate-limit cooldown. Stores candles only if all
        validation checks pass. Sends one series request. Preserves
        the December 4 holdout.
        """
        from backend.market_data.historical import broker_rows, expected_bars, SOURCE
        from backend.market_data.cache import HistoricalCache, _normalize_candle

        # Enforce holdout: never request candles at or after the cutoff.
        from backend.backtesting.window import DEFAULT_HOLDOUT_FROM
        if end >= DEFAULT_HOLDOUT_FROM:
            end = DEFAULT_HOLDOUT_FROM - timedelta(days=1)
        if start > end:
            raise LiveCheckError("Date range is empty after holdout enforcement.")

        result = {
            "token": token,
            "symbol": symbol,
            "interval_requested": interval,
            "from_date": start.isoformat(),
            "to_date": end.isoformat(),
            "http_status": None,
            "interval_echoed": None,
            "status": None,
            "candle_count": -1,
            "validation_result": "skip",
            "validation_error": None,
            "raw_response_keys": [],
            "data_type": None,
            "stored": 0,
            "rate_limited": False,
            "retry_after": None,
            "broker_codes": {},
        }

        with self._lock:
            if self._session is None:
                raise LiveCheckError("Sign in to Kotak before fetching history.")

            # Preserve existing rate-limit cooldown check.
            with self.journal.connect() as db:
                previous = self.journal.setting(db, "historical_cooldown", {})
            if previous.get("retry_at") and datetime.fromisoformat(previous["retry_at"]) > self.now():
                result["rate_limited"] = True
                result["retry_after"] = previous.get("retry_after")
                result["broker_codes"] = previous.get("broker_codes", {})
                self._historical_attempt = {**previous, "deferred": True}
                raise LiveCheckError("Broker rate limit. Historical cooldown is still active.")

            gateway = self._session.connect(prompt=False)
            self._historical_attempt = None

            try:
                payload = gateway._request(
                    "historical_data",
                    neosymbol=f"nse_cm|{token}",
                    interval=interval,
                    from_date=start.isoformat(),
                    to_date=end.isoformat(),
                )
            finally:
                diagnostic = getattr(self._session, "historical_diagnostic", None)
                if diagnostic:
                    self._historical_attempt = {**diagnostic, "interval": interval}
                    if diagnostic.get("cooldown_seconds"):
                        self._historical_attempt["retry_at"] = (
                            self.now() + timedelta(seconds=diagnostic["cooldown_seconds"])
                        ).isoformat()
                        with self.journal.connect() as db:
                            self.journal.save(db, "historical_cooldown", self._historical_attempt)

            # Capture structural diagnostics from the response.
            result["http_status"] = getattr(self._session, "http", None)
            if isinstance(payload, dict):
                result["raw_response_keys"] = sorted(payload.keys())
                result["status"] = str(payload.get("status", payload.get("stat", "")))[:32]
                result["interval_echoed"] = str(payload.get("interval", ""))[:16]
                data = payload.get("data")
                result["data_type"] = type(data).__name__
                if isinstance(data, dict):
                    candles = data.get("candles")
                    result["candle_count"] = len(candles) if isinstance(candles, list) else -1

            # Capture broker codes from diagnostic.
            diag = self._historical_attempt or {}
            result["broker_codes"] = diag.get("broker_codes", {})
            result["retry_after"] = diag.get("retry_after")

            # Validate using the same broker_rows logic as the pilot.
            try:
                expected = expected_bars(start, end, interval)
                outside_dates = []
                rows, ignored = broker_rows(payload, interval, expected, outside_dates=outside_dates)
                result.update(ignored=ignored, outside_session_dates=outside_dates,
                              expected=len(expected))

                # All structural checks passed. Store candles.
                cache = HistoricalCache()
                try:
                    def cached():
                        return {bar.trade_timestamp: bar for bar in cache.load_candles(
                            symbol, token, from_date=start, to_date=end, source=SOURCE)
                                if bar.trade_timestamp in expected}

                    def compare_prices(actual, reference):
                        matches = existing = 0
                        for row in rows:
                            try:
                                bar = _normalize_candle(symbol, token, row)
                            except ValueError:
                                continue
                            other = actual.get(bar.trade_timestamp)
                            if other is not None:
                                existing += 1
                                if all(getattr(bar, field) == getattr(other, field) for field in reference):
                                    matches += 1
                        return dict(compared=existing, matched=matches)

                    fields = ("open", "high", "low", "close", "volume")
                    before = cached()
                    result["previous_ohlcv"] = compare_prices(before, fields)
                    store_result = cache.store_candles(symbol, token, rows, SOURCE)
                    after = cached()
                    result["stored"] = store_result["stored"]
                    result["storage_rejected"] = store_result["skipped"]
                    result["stored_ohlcv"] = compare_prices(after, fields)
                    result["present"] = len(after)
                    result["missing"] = len(expected.keys() - after.keys())
                    result["first_timestamp"] = min(after).isoformat() if after else None
                    result["last_timestamp"] = max(after).isoformat() if after else None
                    result["validation_result"] = "pass"
                    result["validation_error"] = None
                finally:
                    cache.close()
            except ValueError as exc:
                result["validation_result"] = "fail"
                result["validation_error"] = str(exc)
            except Exception as exc:
                result["validation_result"] = "fail"
                result["validation_error"] = f"{type(exc).__name__}: {exc}"

        return result

    def paper_quotes(self, symbols):
        with self._lock:
            if self._session is None:
                raise LiveCheckError("Sign in to Kotak for external paper quotes.")
            gateway = self._session.connect(prompt=False)
            if gateway.public_ip() != self._session.policy.static_ip:
                raise LiveCheckError("Kotak's observed IPv4 no longer matches the policy.")
            if self._paper_tokens is None or self._paper_tokens[0] != symbols:
                self._paper_tokens = (symbols, gateway.cash_tokens(symbols))
            tokens = self._paper_tokens[1]
            data = gateway.quotes(instrument_tokens=[
                {"exchange_segment": "nse_cm", "instrument_token": token} for token in tokens
            ], quote_type="all")
            if not isinstance(data, list):
                raise LiveCheckError("Kotak paper quote request failed.")
            quotes = {}
            for row in data:
                token = str(row["exchange_token"])
                if token not in tokens or token in quotes:
                    continue
                bid = max((amount(level["price"]), int(level["quantity"]))
                          for level in row["depth"]["buy"] if int(level["quantity"]) > 0)
                ask = min((amount(level["price"]), int(level["quantity"]))
                          for level in row["depth"]["sell"] if int(level["quantity"]) > 0)
                quotes[token] = {"symbol": tokens[token], "timestamp": datetime.fromtimestamp(int(row["lstup_time"]), UTC).isoformat(),
                                 "bid": str(bid[0]), "bid_size": bid[1], "ask": str(ask[0]), "ask_size": ask[1]}
            if set(quotes) != set(tokens):
                raise LiveCheckError("Kotak returned an incomplete paper watchlist snapshot.")
            return list(quotes.values())

    def record_cash_evidence(self, payload):
        allowed = {"withdrawable", "ledger_balance", "ledger_as_of"}
        if set(payload) - allowed or "withdrawable" not in payload:
            raise LiveCheckError("Enter the withdrawable balance shown in Neo.")
        has_ledger = "ledger_balance" in payload
        if has_ledger != ("ledger_as_of" in payload):
            raise LiveCheckError("Supply both the closing ledger balance and its date.")
        for key in ("withdrawable", "ledger_balance") if has_ledger else ("withdrawable",):
            value = payload[key]
            pattern = r"[0-9]{1,10}(?:\.[0-9]{1,2})?"
            if key == "ledger_balance":
                pattern = r"-?" + pattern
            if not isinstance(value, str) or not re.fullmatch(pattern, value):
                raise LiveCheckError("Enter INR amounts with up to two decimal places.")
        with self._lock:
            engine = self._execution(self._policy())
            now = self.now().astimezone(IST)
            if has_ledger:
                try:
                    ledger_date = date.fromisoformat(payload["ledger_as_of"])
                except (TypeError, ValueError):
                    raise LiveCheckError("Enter the ledger statement date in YYYY-MM-DD format.") from None
                if ledger_date.isoformat() != payload["ledger_as_of"] or ledger_date > now.date():
                    raise LiveCheckError("Use a ledger date through today in India.")
            funds = engine.funds()
            evidence = dict(payload, reported_at=now.isoformat(), net_when_recorded=funds["net"])
            with self.journal.connect() as db:
                self.journal.save(db, f"cash_evidence:{now.date()}", evidence)
            return self.status()

    def set_budget(self, value):
        budget = amount(value)
        if budget <= 0 or budget > 1_000_000 or budget != budget.quantize(amount("0.01")):
            raise LiveCheckError("Enter a positive INR budget with at most two decimal places.")
        with self._lock:
            policy = self._policy()
            execution = self._execution(policy)
            funds = execution.funds()
            # Effective available balance (verified cash) caps budget allocation.
            withdrawable_balance = None
            try:
                with self.journal.connect(read_only=True) as db:
                    evidence = self.journal.setting(db, f"cash_evidence:{self.now().astimezone(IST).date().isoformat()}")
                    if evidence:
                        withdrawable_balance = evidence.get("withdrawable")
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                withdrawable_balance = None
            buying_power, _ = reconcile_verified_cash(
                funds, withdrawable_balance=withdrawable_balance,
                journal=self.journal, now=self.now,
            )
            today = self.now().astimezone(IST).date().isoformat()
            with self.journal.connect() as db:
                capital = self.journal.capital(db, today, policy.budget, policy.fee_reserve)
                committed = capital["reserved"] + capital["deployed"]
                if budget < max(policy.fee_reserve + amount("0.01"), committed):
                    raise LiveCheckError("Budget must cover committed capital and the charge reserve.")
                if budget - committed > buying_power:
                    raise LiveCheckError(f"Budget exceeds broker buying power plus committed capital (INR {buying_power + committed:.2f}).")
                self.journal.save(db, f"live_budget:{today}", str(budget))
            return self.status()

    def _current_trading_date(self, now=None):
        try:
            return current_trading_date(self.now() if now is None else now)
        except CalendarError as exc:
            raise LiveCheckError(str(exc)) from exc

    def get_trading_date(self):
        """Return the current NSE trading date in IST and the policy's session date."""
        now = self.now()
        trading_date = self._current_trading_date(now)
        policy = self._policy()
        return {
            "current_ist": now.astimezone(IST).isoformat(),
            "current_trading_date": trading_date.isoformat(),
            "policy_session_date": policy.session_date.isoformat(),
            "session_matches_trading_date": policy.session_date == trading_date,
            "is_trading_day": NSE_CALENDAR.is_trading_day(trading_date),
        }

    def set_trading_date(self, date_str):
        """Set the policy session date to a verified NSE trading date.

        Does not confirm any broker eligibility. The operator must still confirm
        MIS eligibility and cutoff separately before trading.
        """
        try:
            day = date.fromisoformat(date_str)
        except (TypeError, ValueError):
            raise LiveCheckError("Enter the trading date in YYYY-MM-DD format.")
        try:
            trading_day = NSE_CALENDAR.is_trading_day(day)
        except CalendarError as exc:
            raise LiveCheckError(str(exc)) from exc
        if not trading_day:
            raise LiveCheckError(
                f"{day.isoformat()} is not an NSE cash trading day. "
                "Review the date against the NSE holiday calendar."
            )
        with self._lock:
            policy = self._policy()
            data = json.loads(self.policy_path.read_bytes())
            data["session_date"] = day.isoformat()
            self.policy_path.write_text(json.dumps(data, indent=2))
            return self.status()

    def get_mis_policy(self):
        """Return MIS policy configuration from the local policy file.

        MIS eligibility is validated order-specifically through authenticated
        RMS margin preflight, not as a daily blanket confirmation.
        """
        policy = self._policy()
        eligibility = policy.broker_eligibility
        return {
            "session_date": policy.session_date.isoformat(),
            "current_trading_date": self._current_trading_date().isoformat(),
            "mis_broker_cutoff_ist": eligibility.mis_broker_cutoff.isoformat(),
            "eligibility_date_scoped": True,
            "rms_preflight_required": True,
        }

    def set_mis_policy(self, payload):
        """Set MIS policy configuration fields.

        Only the broker cutoff may be configured here. MIS eligibility is
        validated order-specifically through authenticated RMS margin preflight,
        not as a daily manual confirmation.
        """
        allowed = {"mis_broker_cutoff_ist"}
        if not set(payload) <= allowed:
            raise LiveCheckError("Only the broker cutoff may be set here.")
        with self._lock:
            policy = self._policy()
            data = json.loads(self.policy_path.read_bytes())
            if "mis_broker_cutoff_ist" in payload:
                try:
                    cutoff = time.fromisoformat(str(payload["mis_broker_cutoff_ist"]))
                except (TypeError, ValueError):
                    raise LiveCheckError("Enter the broker cutoff in HH:MM IST format.")
                data["mis_broker_cutoff_ist"] = cutoff.isoformat()
            self.policy_path.write_text(json.dumps(data, indent=2))
            return self.get_mis_policy()

    def status(self):
        view = self.journal.view()
        session_status = view.get("session")
        if session_status and session_status.get("state") == "ACTIVE" and session_status.get("expires_at"):
            if datetime.fromisoformat(session_status["expires_at"]) <= self.now():
                session_status["state"] = "EXPIRED"
        result = {"available_cash": None, "available_cash_source": None, "net_funds": None,
                  "funds_as_of": view.get("funds_as_of"),
                  "capital": None, "session": session_status, "connected_here": self._session is not None}
        result["health"] = dict(getattr(self._session, "health", {}))
        result["stale"] = not (self._session and (session_status or {}).get("state") == "ACTIVE"
                               and not view.get("funds_failed") and recent(view.get("funds_as_of"), self.now()))
        withdrawable_balance = None
        if self.policy_path.is_file() and self.journal.path.is_file():
            day = self.now().astimezone(IST).date().isoformat()
            with self.journal.connect(read_only=True) as db:
                evidence = self.journal.setting(db, f"cash_evidence:{day}")
                if evidence:
                    withdrawable_balance = evidence.get("withdrawable")
        if view.get("funds") and not result["stale"]:
            funds = view["funds"]
            cash, cash_source = reconcile_verified_cash(
                funds, withdrawable_balance=withdrawable_balance,
                journal=self.journal, now=self.now,
            )
            result["available_cash"] = str(cash)
            result["available_cash_source"] = cash_source
            result["net_funds"] = funds["net"]
            result["reported_notional_cash"] = funds["cash"]
            result["reported_collateral"] = funds.get("collateral")
        result["cash_reconciliation"] = {"status": "unavailable"}
        if self.policy_path.is_file() and self.journal.path.is_file():
            policy = self._policy()
            day = self.now().astimezone(IST).date().isoformat()
            with self.journal.connect(read_only=True) as db:
                evidence = self.journal.setting(db, f"cash_evidence:{day}")
                result["cash_reconciliation"] = compare_cash_evidence(result["net_funds"], evidence, day)
                capital = self.journal.capital(
                    db, day, policy.budget, policy.fee_reserve,
                    mis_daily_limit=policy.mis_daily_entry_limit,
                )
                result["capital"] = {
                    key: (str(value) if isinstance(value, Decimal) else value)
                    for key, value in capital.items()
                }
            trading_date = self._current_trading_date()
            result["session_date"] = day
            result["current_trading_date"] = trading_date.isoformat()
            result["session_matches_trading_date"] = policy.session_date == trading_date
            result["mis_broker_cutoff_ist"] = policy.mis_broker_cutoff.isoformat()
            result["rms_preflight_required"] = True
        return result


def compare_cash_evidence(net, evidence, day):
    """Compare observations for display only. Execution uses fresh broker responses."""
    if net is None:
        return {"status": "unavailable"}
    if evidence is None:
        return {"status": "awaiting_evidence"}
    withdrawable = amount(evidence["withdrawable"])
    difference = amount(net) - withdrawable
    result = dict(evidence, net_difference=str(difference), net_matches=difference == 0)
    if "ledger_balance" in evidence:
        result["ledger_difference"] = str(amount(evidence["ledger_balance"]) - withdrawable)
    if difference != 0:
        result["status"] = "review_difference"
    elif "ledger_balance" not in evidence:
        result["status"] = "awaiting_ledger"
    elif evidence["ledger_as_of"] != day:
        result["status"] = "ledger_outdated"
    elif amount(result["ledger_difference"]) != 0:
        result["status"] = "review_difference"
    else:
        result["status"] = "amounts_match"
    return result


def recent(value, now):
    try:
        at = datetime.fromisoformat(value)
        return (at.astimezone(IST).date() == now.astimezone(IST).date()
                and 0 <= (now - at).total_seconds() < 120)
    except (TypeError, ValueError, OverflowError):
        return False


class DashboardPaper:
    """Persist browser settings and use a separate watcher directory for each revision."""

    def __init__(self, root, settings, broker_quotes, *, cache_factory=None,
                 instruments=None, now_fn=None, poll_seconds=5.0,
                 live_market_data=None, research_journal=None):
        self.root, self.settings = root, settings
        self.broker_quotes = broker_quotes
        self.cache_factory = cache_factory
        self.instruments = instruments
        self.now_fn = now_fn
        self.poll_seconds = poll_seconds
        self.live_market_data = live_market_data
        self.research_journal = research_journal
        self.controller = None
        self.config = None
        self.lock = Lock()
        if settings.path.is_file():
            with settings.connect(read_only=True) as db:
                saved = settings.setting(db, "paper_setup")
            if saved:
                self._configure(**saved)

    def _configure(self, config, revision):
        output = self.root / f"session-{revision}"
        output.mkdir(parents=True, exist_ok=True)
        path = output / "config.json"
        atomic_write(path, json.dumps(config))
        self.config = config
        if strategy_enabled(config):
            self.controller = StrategyPaperSessionController(
                path, output / "quotes.json", output, browser_config=config,
                broker_quotes=self.broker_quotes, live_market_data=self.live_market_data,
                cache_factory=self.cache_factory,
                instruments=self.instruments, now_fn=self.now_fn,
                poll_seconds=self.poll_seconds,
                research_journal=self.research_journal,
            )
        else:
            self.controller = PaperSession(path, output / "quotes.json", output, browser_config=config,
                                           broker_quotes=self.broker_quotes)

    def save(self, config):
        if (not set(config) <= PAPER_CONFIG_FIELDS
                or any(set(session) != {"open", "entries_until", "exit_after", "close"}
                       for session in config["sessions"].values())
                or any(set(rule) != {"buy_limit", "stop", "target"} for rule in config["rules"].values())):
            raise SessionConflict("Paper settings contain unsupported fields.")
        if "strategy" in config:
            validate_strategy_config(config["strategy"])
        validate_config(config)
        with self.lock:
            if self.controller and self.controller.status()["state"] in {"running", "stopping"}:
                raise SessionConflict("Stop the paper session before changing its settings.")
            if config == self.config:
                return self.config
            with self.settings.connect() as db:
                previous = self.settings.setting(db, "paper_setup", {})
                revision = previous.get("revision", 0) + 1
                self._configure(config, revision)
                self.settings.save(db, "paper_setup", {"config": config, "revision": revision})
        return config

    def strategy_configuration(self) -> dict:
        """Return the effective strategy/evaluation configuration read-only."""
        raw = (self.config or {}).get("strategy")
        if raw is None:
            resolved = validate_strategy_config(None)
            resolved["enabled"] = False
        else:
            resolved = validate_strategy_config(raw)
        return resolved

    def update_strategy(self, update):
        """Update only the strategy block of the saved PAPER setup."""
        with self.lock:
            if (self.controller is not None
                    and self.controller.status()["state"] in {"running", "stopping"}):
                raise SessionConflict("Stop the paper session before changing its settings.")
            if not self.config:
                raise SessionConflict(
                    "Save a paper session setup before configuring strategy research."
                )
            current = json.loads(json.dumps(self.config))
            strategy = dict(current.get("strategy") or {})
            for key in ("enabled", "strategies", "max_concurrent_positions",
                        "signal_mode", "live_symbols", "evaluation_mode"):
                if key in update:
                    strategy[key] = update[key]
            if "portfolios" in update:
                if update["portfolios"]:
                    strategy["portfolios"] = update["portfolios"]
                else:
                    strategy.pop("portfolios", None)
            if strategy.get("evaluation_mode", "shared") == "shared":
                strategy.pop("portfolios", None)
            if strategy.get("signal_mode", "historical") != "live":
                strategy.pop("live_symbols", None)
            if "enabled" not in strategy:
                strategy["enabled"] = True
            validate_strategy_config(strategy)
            current["strategy"] = strategy
        return self.save(current)

    def action(self, action):
        with self.lock:
            if self.controller is None:
                raise SessionConflict("Save paper session settings before starting.")
            if action == "start":
                return self.controller.start()
            if action == "stop":
                return self.controller.stop()
            return self.controller.set_paused(action == "pause")
