"""Session, eligibility, price policy and MIS exposure assessment."""

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from ipaddress import IPv4Address

from backend.core.market_time import (
    CalendarError, IST, MIS_BROKER_CUTOFF, MIS_ENTRY_END, MIS_ESCALATE, MIS_EXIT_WARNING,
    NSE_CALENDAR,
)
from backend.core.order_state import ACTIVE, TERMINAL
from backend.brokers.kotak.client import LiveCheckError, amount


@dataclass(frozen=True)
class SessionConfig:
    """Daily NSE trading session configuration.

    These are daily market parameters: the trading date, open and close times.
    They can be set from the NSE calendar or reviewed manually, but they are
    distinct from broker eligibility confirmations.
    """
    session_date: date
    opens: time
    closes: time

    def is_trading_day(self) -> bool:
        try:
            return NSE_CALENDAR.is_trading_day(self.session_date)
        except CalendarError:
            return False


@dataclass(frozen=True)
class BrokerEligibility:
    """Broker-confirmed eligibility and cutoff settings.

    These are operator confirmations obtained from Kotak (account eligibility,
    IP whitelist, sandbox review, instrument verification). They are distinct
    from MIS margin preflight, which is performed order-specifically against
    the broker's RMS for each proposed order rather than as a daily blanket
    confirmation.
    """
    account_confirmed: bool
    ip_whitelisted: bool
    sandbox_reviewed: bool
    instrument_confirmed: bool
    sell_settlement_confirmed: bool = False
    mis_broker_cutoff: time = MIS_BROKER_CUTOFF


def mis_risk(view, now):
    """Read-only cutoff assessment. Every exit still needs operator approval."""
    local = now.astimezone(IST)
    orders = view.get("mis_orders", [])
    positions = view.get("mis_positions", [])
    quantity = sum(row["net_quantity"] for row in positions)
    expected = sum((1 if row["side"] == "B" else -1) * row["executed_quantity"] for row in orders)
    active = [row for row in orders if row["state"] not in TERMINAL]
    exposed = any(row["net_quantity"] for row in positions) or expected or active
    level, message = "clear", "No recorded open MIS exposure."
    if exposed:
        checked = view.get("mis_positions_as_of")
        age = (now - datetime.fromisoformat(checked)).total_seconds() if checked else None
        today = local.date().isoformat()
        previous_balance = sum((1 if row["side"] == "B" else -1) * row["executed_quantity"]
                               for row in orders if row["trade_date"] < today)
        old = previous_balance != 0 or any(row["trade_date"] < today for row in active)
        uncertain = any(row["state"] not in ACTIVE for row in active)
        failed_exit = any(row["side"] == "S" and row["state"] in {"REJECTED", "CANCELLED"}
                          and row["trade_date"] == local.date().isoformat() for row in orders)
        if (age is None or not 0 <= age <= 90 or quantity != expected or quantity not in (0, 1)
                or any(row["net_quantity"] < 0 for row in positions)
                or old or uncertain or failed_exit or local.time() >= MIS_ESCALATE):
            level = "urgent"
            message = ("Check MIS orders, fills and positions in Kotak immediately. Resolve outstanding orders "
                       "before closing exposure. Contact the broker if exit or reconciliation fails.")
        elif local.time() >= MIS_ENTRY_END and any(row["side"] == "B" for row in active):
            level = "exit"
            message = "The entry window closed. Review and cancel the pending MIS buy, then check for fills."
        elif local.time() >= MIS_EXIT_WARNING or view.get("halted"):
            level = "exit"
            message = "Review and cancel pending entries. Authorize the exit and verify zero exposure in Kotak."
        else:
            level = "watch"
            message = "Monitor MIS exposure. Review exits by 14:45 IST and verify a flat position before broker cutoff."
    return {"level": level, "message": message, "quantity": quantity}


class Mode(str, Enum):
    PAPER = "PAPER"
    LIVE_TEST = "LIVE_TEST"
    LIVE_AUTO = "LIVE_AUTO"


@dataclass(frozen=True)
class Policy:
    symbol: str
    token: str
    budget: Decimal
    fee_reserve: Decimal
    tick: Decimal
    lower: Decimal
    upper: Decimal
    static_ip: str
    session_date: date
    opens: time
    closes: time
    account_confirmed: bool
    ip_whitelisted: bool
    sandbox_reviewed: bool
    instrument_confirmed: bool
    sell_settlement_confirmed: bool = False
    mis_broker_cutoff: time = MIS_BROKER_CUTOFF
    mis_daily_entry_limit: int = 1

    @property
    def session_config(self) -> SessionConfig:
        return SessionConfig(session_date=self.session_date, opens=self.opens, closes=self.closes)

    @property
    def broker_eligibility(self) -> BrokerEligibility:
        return BrokerEligibility(
            account_confirmed=self.account_confirmed,
            ip_whitelisted=self.ip_whitelisted,
            sandbox_reviewed=self.sandbox_reviewed,
            instrument_confirmed=self.instrument_confirmed,
            sell_settlement_confirmed=self.sell_settlement_confirmed,
            mis_broker_cutoff=self.mis_broker_cutoff,
        )

    @classmethod
    def from_file(cls, path):
        data = json.loads(path.read_bytes())
        return cls(
            symbol=data["symbol"], token=data["instrument_token"],
            budget=amount(data.get("budget_inr", "200")),
            fee_reserve=amount(data["fee_reserve_inr"]), tick=amount(data["tick_size_inr"]),
            lower=amount(data["lower_circuit_inr"]), upper=amount(data["upper_circuit_inr"]),
            static_ip=str(IPv4Address(data["whitelisted_ipv4"])),
            session_date=date.fromisoformat(data["session_date"]),
            opens=time.fromisoformat(data["open_ist"]), closes=time.fromisoformat(data["close_ist"]),
            account_confirmed=data.get("account_eligibility_confirmed") is True,
            ip_whitelisted=data.get("static_ip_whitelist_confirmed") is True,
            sandbox_reviewed=data.get("sandbox_reviewed") is True,
            instrument_confirmed=data.get("instrument_and_session_verified") is True,
            sell_settlement_confirmed=data.get("sell_settlement_confirmed") is True,
            mis_broker_cutoff=time.fromisoformat(data.get("mis_broker_cutoff_ist", "15:05")),
            mis_daily_entry_limit=data.get("mis_daily_entry_limit", 1),
        )

    def validate(self):
        if type(self.mis_daily_entry_limit) is not int or self.mis_daily_entry_limit < 1:
            raise LiveCheckError("MIS daily entry limit must be a positive integer.")
        if (not re.fullmatch(r"[A-Z0-9&._-]{1,30}-EQ", self.symbol) or
                not re.fullmatch(r"[1-9][0-9]{0,11}", self.token)):
            raise LiveCheckError("An exact NSE cash EQ symbol and instrument token are required.")
        if not (0 < self.lower < self.upper and 0 < self.tick <= self.upper
                and Decimal("0.01") <= self.tick and self.tick == self.tick.quantize(Decimal("0.01"))
                and 0 < self.fee_reserve < self.budget):
            raise LiveCheckError("Invalid verified price bounds, tick, or test budget.")
        ip = IPv4Address(self.static_ip)
        if ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_private or ip.is_link_local:
            raise LiveCheckError("Enter the public static IPv4 whitelisted at Kotak.")
        if (self.opens.tzinfo is not None or self.closes.tzinfo is not None
                or not time(9, 15) <= self.opens < self.closes <= time(15, 15)):
            raise LiveCheckError("Use an explicitly reviewed regular NSE cash session in India time.")
        try:
            trading_day = NSE_CALENDAR.is_trading_day(self.session_date)
        except CalendarError as exc:
            raise LiveCheckError(str(exc)) from exc
        if not trading_day:
            raise LiveCheckError(
                f"Session date {self.session_date.isoformat()} is not an NSE cash trading day. "
                "Review the date against the NSE holiday calendar."
            )

    def price(self, price):
        price = amount(price)
        if (price <= 0 or price < self.lower or price > self.upper or price > self.budget or price % self.tick
                or price != price.quantize(Decimal("0.01"))):
            raise LiveCheckError("Limit price must be within the reviewed band and on the approved tick.")
        if price + self.fee_reserve > self.budget:
            raise LiveCheckError("Limit price plus the charge reserve exceeds the test budget.")
        return price.quantize(Decimal("0.01"))
