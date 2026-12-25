"""One-share read-only MIS margin diagnostics using the dashboard's broker session."""
import re
import sqlite3

from backend.accounting.charges import estimate_charges
from backend.brokers.kotak.client import LiveCheckError, amount
from backend.brokers.kotak.quotes import QuoteCheckError, read_rest_depth
from backend.core.market_time import IST
from backend.risk.funding import reconcile_verified_cash


def _parse_rupees(raw, label):
    if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", str(raw)):
        raise LiveCheckError(f"Enter a positive {label} in rupees, to the nearest paisa.")
    value = amount(raw)
    if not 0 < value <= 1_000_000:
        raise LiveCheckError(f"{label.capitalize()} must be greater than zero and at most INR 1,000,000.")
    return value


def _quote_error(timestamp, now):
    if (not 0 <= (now - timestamp).total_seconds() <= 30
            or now.astimezone(IST).date() != timestamp.astimezone(IST).date()):
        return "Quote timestamp is stale or in the future."
    return None


def _read_quote(broker, token, tick, now):
    try:
        at, bid, ask = read_rest_depth(broker, token)
        if ask[0] % tick or bid[0] % tick:
            raise LiveCheckError("Quoted bid or ask is off tick.")
        error = _quote_error(at, now())
        if error:
            raise LiveCheckError(error)
        return at, bid[0], ask[0]
    except QuoteCheckError as exc:
        raise LiveCheckError(str(exc)) from None
    except (ArithmeticError, KeyError, TypeError, IndexError, ValueError, OverflowError, OSError):
        raise LiveCheckError("The broker depth payload is incomplete or invalid.") from None


def preview(service, payload):
    symbol = payload.get("symbol")
    if (not {"symbol", "budget"} <= payload.keys() <= {"symbol", "budget", "limit"}
            or not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9&._-]{1,30}-EQ", symbol)):
        raise LiveCheckError("Supply an exact NSE equity symbol, budget and optional diagnostic limit.")
    budget = _parse_rupees(payload["budget"], "budget")
    limit = _parse_rupees(payload["limit"], "limit") if "limit" in payload else None

    with service._lock:
        engine = service._execution(service._policy())
        broker = engine.broker
        try:
            token, tick = broker.cash_instrument(symbol)
        except LiveCheckError:
            raise
        except Exception:
            raise LiveCheckError("Instrument lookup failed before reaching the Margin API.") from None
        if limit is not None and limit % tick:
            raise LiveCheckError(f"Diagnostic limit must align with the INR {tick} tick.")
        at = bid = ask = quote_error = None
        try:
            at, bid, ask = _read_quote(broker, token, tick, service.now)
        except LiveCheckError as exc:
            quote_error = str(exc)
        except Exception as exc:
            quote_error = f"The quote service could not complete the request ({type(exc).__name__})."
        if limit is None and quote_error:
            raise LiveCheckError(f"Market quote: {quote_error} Margin API was not called.")

        price = limit if limit is not None else ask
        try:
            rms = broker.margin_evidence(token, "B", price, product="MIS")
        except LiveCheckError:
            raise
        except Exception as exc:
            raise LiveCheckError(f"Margin API request failed before an RMS response was available ({type(exc).__name__}).") from None

        buy_fee, sell_fee = (amount(estimate_charges("MIS", side, price)["total"]) for side in "BS")
        reserve = max(engine.policy.fee_reserve, buy_fee + sell_fee)
        needed = None if rms["ordMrgn"] is None else max(price, amount(rms["ordMrgn"])) + reserve
        funds = {}
        cash = None
        cash_source = None
        funding_error = None
        try:
            funds = engine.funds()
            # Load operator-verified Neo withdrawable balance for collateral-as-cash check.
            withdrawable_balance = None
            try:
                journal = getattr(service, "journal", None)
                if journal is not None:
                    day = service.now().astimezone(IST).date().isoformat()
                    with journal.connect(read_only=True) as db:
                        cash_evidence = journal.setting(db, f"cash_evidence:{day}")
                        if cash_evidence:
                            withdrawable_balance = cash_evidence.get("withdrawable")
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, AttributeError):
                withdrawable_balance = None
            if rms["avlCash"] is not None:
                cash, cash_source = reconcile_verified_cash(
                    funds, amount(rms["avlCash"]), withdrawable_balance=withdrawable_balance,
                    journal=getattr(service, "journal", None), now=service.now,
                )
        except LiveCheckError as exc:
            funding_error = str(exc)
        except Exception:
            funding_error = "Limits API or local funds refresh could not complete."
        if at is not None:
            quote_error = _quote_error(at, service.now())
        return {
            "symbol": symbol, "product": "MIS", "quantity": 1, "budget": str(budget),
            "price_source": "hypothetical_limit" if limit is not None else "current_ask",
            "limit": str(price), "quote_time": at.isoformat() if at else None,
            "bid": str(bid) if bid is not None else None,
            "ask": str(ask) if ask is not None else None, "quote_error": quote_error,
            **rms, "estimated_buy_fees": str(buy_fee), "estimated_purchase": str(price + buy_fee),
            "estimated_exit_fees_same_price": str(sell_fee), "reserve": str(reserve),
            "required_cash": str(needed) if needed is not None else None,
            "verified_cash": str(cash) if cash is not None else None,
            "verified_cash_source": cash_source,
            "net": funds.get("net"), "reported_notional_cash": funds.get("cash"),
            "reported_collateral": funds.get("collateral"), "funding_error": funding_error,
            "funded": bool(rms["rms_passed"] and cash is not None and needed is not None
                           and (limit is not None or not quote_error) and min(budget, cash) >= needed),
            "eligibility": "One-share MIS margin estimate only. Account permission and execution checks are separate.",
        }
