"""Loopback-only dashboard services for broker reads and paper configuration."""

import json
from datetime import datetime
from threading import Lock

from kotak_live import LiveCheckError, amount
from kotak_session import KotakSession
from live_execution import IST, UTC, Mode, Policy, SupervisedExecution, verified_cash
from live_test import authenticate
from night_trader import atomic_write, validate_config
from paper_session import PaperSession, SessionConflict


PAPER_CONFIG_FIELDS = {
    "mode", "currency", "data_label", "starting_cash_inr", "max_position_inr", "risk_per_entry_inr",
    "daily_loss_inr", "max_entries_per_day", "max_quote_age_seconds", "max_spread_bps", "fee_bps",
    "fixed_fee_inr", "slippage_bps", "sessions", "rules",
}


class DashboardKotak:
    def __init__(self, journal, policy_path, *, login=authenticate, now=lambda: datetime.now(IST)):
        self.journal, self.policy_path, self.login, self.now = journal, policy_path, login, now
        self._lock = Lock()
        self._session = None
        self._paper_tokens = None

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
            if self._session is not None:
                session, self._session = self._session, None
                self._paper_tokens = None
                session.__exit__(None, None, None)

    def _execution(self, policy):
        if self._session is None:
            raise LiveCheckError("Sign in to Kotak before continuing.")
        return SupervisedExecution(self._session.connect(prompt=False), self.journal, policy, mode=Mode.LIVE_TEST)

    def _refresh(self, policy):
        execution = self._execution(policy)
        execution.funds()
        execution.refresh()
        self._session.mark_reconciled()
        return self.status()

    def refresh(self):
        with self._lock:
            return self._refresh(self._policy())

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

    def set_budget(self, value):
        budget = amount(value)
        if budget <= 0 or budget > 1_000_000 or budget != budget.quantize(amount("0.01")):
            raise LiveCheckError("Enter a positive INR budget with at most two decimal places.")
        with self._lock:
            policy = self._policy()
            execution = self._execution(policy)
            funds = execution.funds()
            _, cash = verified_cash(funds)
            today = self.now().astimezone(IST).date().isoformat()
            with self.journal.connect() as db:
                capital = self.journal.capital(db, today, policy.budget, policy.fee_reserve)
                committed = capital["reserved"] + capital["deployed"]
                if budget < max(policy.fee_reserve + amount("0.01"), committed):
                    raise LiveCheckError("Budget must cover committed capital and the charge reserve.")
                if budget - committed > cash:
                    raise LiveCheckError(f"Budget exceeds verified cash plus committed capital (INR {cash + committed:.2f}).")
                self.journal.save(db, f"live_budget:{today}", str(budget))
            return self.status()

    def status(self):
        view = self.journal.view()
        session_status = view.get("session")
        if session_status and session_status.get("state") == "ACTIVE" and session_status.get("expires_at"):
            if datetime.fromisoformat(session_status["expires_at"]) <= self.now():
                session_status["state"] = "EXPIRED"
        result = {"available_cash": None, "net_funds": None, "funds_as_of": view.get("funds_as_of"),
                  "capital": None, "session": session_status, "connected_here": self._session is not None}
        if view.get("funds"):
            funds = view["funds"]
            _, cash = verified_cash(funds)
            result["available_cash"] = str(cash)
            result["net_funds"] = funds["net"]
        if self.policy_path.is_file() and self.journal.path.is_file():
            policy = self._policy()
            day = self.now().astimezone(IST).date().isoformat()
            with self.journal.connect(read_only=True) as db:
                result["capital"] = {key: str(value) for key, value in
                                     self.journal.capital(db, day, policy.budget, policy.fee_reserve).items()}
            result["session_date"] = day
        return result


class DashboardPaper:
    """Persist browser settings and use a separate watcher directory for each revision."""

    def __init__(self, root, settings, broker_quotes):
        self.root, self.settings = root, settings
        self.broker_quotes = broker_quotes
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
        self.controller = PaperSession(path, output / "quotes.json", output, browser_config=config,
                                       broker_quotes=self.broker_quotes)

    def save(self, config):
        if (not set(config) <= PAPER_CONFIG_FIELDS
                or any(set(session) != {"open", "entries_until", "exit_after", "close"}
                       for session in config["sessions"].values())
                or any(set(rule) != {"buy_limit", "stop", "target"} for rule in config["rules"].values())):
            raise SessionConflict("Paper settings contain unsupported fields.")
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

    def action(self, action):
        with self.lock:
            if self.controller is None:
                raise SessionConflict("Save paper session settings before starting.")
            if action == "start":
                return self.controller.start()
            if action == "stop":
                return self.controller.stop()
            return self.controller.set_paused(action == "pause")
