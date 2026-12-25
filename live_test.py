"""Local terminal for the supervised Kotak one-share test."""

import argparse
import json
import os
import shlex
import sqlite3
import sys
from dataclasses import replace
from datetime import datetime
from getpass import GetPassWarning
from pathlib import Path

from kotak_live import KotakGateway, LiveCheckError, amount
from kotak_quote_check import QuoteCheckError, check_rest_depth, local_credential, secret
from kotak_session import KotakSession
from backend.core.market_time import IST
from backend.persistence.live_journal import LIVE_DB, Journal
from backend.risk.policy import Mode, Policy
from backend.execution.live.engine import SupervisedExecution


COMMANDS = (
    "status", "halt", "check", "quote", "sync", "funds", "margin", "history",
    "order-status", "trade-book", "positions", "holdings", "buy", "sell", "modify", "cancel",
)
WRITES = {"buy", "sell", "modify", "cancel"}


def authenticate(totp=None):
    os.environ["NEO_LOG_LEVEL"] = "NOLOG"
    os.environ["NEO_LOG_FILE_ENABLED"] = "false"
    from httpx import HTTPTransport
    from neo_api_client import NeoAPI
    from neo_api_client.logger import setup_logging

    setup_logging(level="NOLOG", file_level="NOLOG", file_enabled=False)

    allow_prompt = totp is None
    token = local_credential("NEO_CONSUMER_KEY", "Kotak application token: ", allow_prompt=allow_prompt)
    mobile = local_credential("NEO_MOBILE_NUMBER", "Registered mobile with country code: ", allow_prompt=allow_prompt)
    account = local_credential("NEO_UCC", "Kotak UCC: ", allow_prompt=allow_prompt)
    transport = HTTPTransport(local_address="0.0.0.0", retries=0)
    client = NeoAPI(consumer_key=token, environment="prod", transport=transport)
    http = client.api_client.rest_client.session
    http.follow_redirects = False
    try:
        mpin = local_credential("NEO_MPIN", "Kotak MPIN: ", allow_prompt=allow_prompt)
        login = client.totp_login(mobile_number=mobile, ucc=account,
                                  totp=secret("Current Kotak TOTP: ") if totp is None else totp)
        if not isinstance(login, dict) or login.get("data", {}).get("status") != "success":
            raise LiveCheckError("Kotak did not accept the TOTP login.")
        validation = client.totp_validate(mpin=mpin)
        if not isinstance(validation, dict) or validation.get("data", {}).get("status") != "success":
            raise LiveCheckError("Kotak did not validate the session.")
        return KotakGateway(client), account
    except BaseException:
        http.close()
        raise


def command_arguments(parser, *, interactive=False):
    choices = (*COMMANDS, "exit") if interactive else (*COMMANDS, "session")
    parser.add_argument("command", nargs="?", default="status", choices=choices)
    parser.add_argument("--limit", help="Explicit limit in INR")
    parser.add_argument("--order-id", help="Broker ID of a reconciled test order")
    parser.add_argument("--side", choices=["B", "S"], default="B", help="Side for the margin preview")


def validate_command(parser, args, armed):
    if args.command in ("buy", "sell", "modify", "margin") and args.limit is None:
        parser.error("Provide --limit in INR.")
    if args.command in ("modify", "cancel", "history", "order-status") and not args.order_id:
        parser.error("Provide --order-id.")
    if args.command in WRITES and not armed:
        raise LiveCheckError("LIVE_TEST writes are disabled.")


def run_command(args, journal, policy, session, armed):
    command = args.command
    if command == "status":
        return journal.view()
    if command == "halt":
        journal.halt()
        return {"halted": True, "next": "Check Kotak for existing open orders and positions."}
    if journal.path.is_file():
        with journal.connect(read_only=True) as db:
            day = datetime.now(IST).date().isoformat()
            allocation = journal.setting(db, f"live_budget:{day}")
        if allocation is not None:
            policy = replace(policy, budget=amount(allocation))
    if command in ("buy", "sell", "modify", "margin"):
        policy.price(args.limit)

    gateway = session.connect()
    if command in {"buy", "sell", "modify"}:
        session.require_reconciled_session()
    execution = SupervisedExecution(gateway, journal, policy, mode=Mode.LIVE_TEST, armed=armed)
    if command == "check":
        matches = execution.preflight()
        gateway.verify_instrument(policy.symbol, policy.token, policy.tick)
        execution.funds()
        execution.refresh()
        return {"broker_read_access": "verified", "instrument_and_tick": "verified",
                "observed_ipv4_matches_policy": matches,
                "order_permission": "not exercised", "dashboard": journal.view()}
    if command == "quote":
        check_rest_depth(gateway, policy.token)
        return None
    if command == "funds":
        return execution.funds()
    if command == "margin":
        return execution.margin(args.side, args.limit)
    if command in ("history", "order-status"):
        owned = {order["broker_id"] for order in journal.view()["orders"]}
        if args.order_id not in owned:
            raise LiveCheckError("Choose an order ID belonging to this test journal.")
        return gateway.history(args.order_id) if command == "history" else gateway.status(args.order_id)
    if command in ("sync", "positions", "holdings", "trade-book"):
        execution.refresh()
        if command == "sync":
            session.mark_reconciled()
        view = journal.view()
        if command == "sync":
            return view
        if command == "positions":
            return view["positions"]
        if command == "holdings":
            return view["test_holding"]
        return [{"order_id": order["broker_id"], "fills": order["fills"]} for order in view["orders"]]
    if command in ("buy", "sell"):
        identifier = execution.place("B" if command == "buy" else "S", args.limit, input)
        return {"broker_order_id": identifier, "state": "RECEIVED",
                "next": "Run sync. Acceptance alone does not establish a fill."}
    execution.amend(args.order_id, command, input, args.limit)
    return {"state": "ACTION_PENDING", "next": "Run sync to confirm the broker result."}


def show_result(result):
    if result is not None:
        print(json.dumps(result, indent=2))


def supervised_terminal(journal, policy, session, armed):
    parser = argparse.ArgumentParser(prog="kotak")
    command_arguments(parser, interactive=True)
    print("Supervised Kotak terminal. Try check, quote, funds, sync, or exit. Broker writes require manual confirmation.")
    while True:
        try:
            line = input("kotak> ").strip()
            if not line:
                continue
            args = parser.parse_args(shlex.split(line))
            if args.command == "exit":
                return
            validate_command(parser, args, armed)
            show_result(run_command(args, journal, policy, session, armed))
        except SystemExit:
            continue
        except (EOFError, KeyboardInterrupt):
            print()
            return
        except (LiveCheckError, QuoteCheckError) as error:
            print(error, file=sys.stderr)
        except Exception as error:
            print(f"Kotak command failed ({type(error).__name__}). Check the journal before retrying.", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=[mode.value for mode in Mode], default=Mode.PAPER.value)
    parser.add_argument("--config", type=Path, help="Locally reviewed live-test policy JSON")
    command_arguments(parser)
    args = parser.parse_args(argv)
    journal = Journal(LIVE_DB)
    mode = Mode(args.mode)
    if mode == Mode.LIVE_AUTO:
        parser.exit(1, "LIVE_AUTO is disabled.\n")
    if mode == Mode.PAPER:
        if args.command != "status":
            parser.exit(1, "PAPER is the default. Use the paper engine for simulation.\n")
        print("PAPER mode. No Kotak request was made.")
        return 0
    if args.command in ("status", "halt"):
        show_result(run_command(args, journal, None, None, False))
        return 0
    if not args.config:
        parser.error("Provide the locally reviewed --config.")
    armed = os.environ.get("NIGHT_TRADER_ENABLE_LIVE_TEST") == "YES"
    try:
        validate_command(parser, args, armed)
        policy = Policy.from_file(args.config)
        policy.validate()
        with KotakSession(journal, policy, authenticate) as session:
            if args.command == "session":
                supervised_terminal(journal, policy, session, armed)
            else:
                show_result(run_command(args, journal, policy, session, armed))
    except ImportError:
        parser.exit(1, "Install the pinned Kotak SDK from requirements-kotak.txt.\n")
    except (EOFError, KeyboardInterrupt, GetPassWarning):
        parser.exit(1, "\nLocal credential entry or confirmation was interrupted. Check the journal before retrying.\n")
    except (LiveCheckError, QuoteCheckError) as exc:
        parser.exit(1, f"{exc}\n")
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        parser.exit(1, "Unable to read the reviewed policy or reconcile the local test journal.\n")
    except Exception as exc:
        parser.exit(1, f"Kotak check failed ({type(exc).__name__}). Check the journal before retrying.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
