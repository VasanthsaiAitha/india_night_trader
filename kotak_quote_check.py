"""Sample Kotak market depth in a local terminal using masked credentials."""

import argparse
import asyncio
import logging
import os
import warnings
from decimal import Decimal
from datetime import datetime, timezone
from getpass import GetPassWarning, getpass
from pathlib import Path


LOG_PATH = Path(__file__).resolve().parent / "output" / "kotak_quote_check.log"


class QuoteCheckError(Exception):
    """A fixed, credential-free diagnostic for the terminal and log."""

def secret(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        value = getpass(prompt).strip()
    if not value:
        raise QuoteCheckError("Missing credential.")
    return value


def local_credential(key, prompt, path=Path(__file__).resolve().with_name(".env"), *, allow_prompt=True):
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == key and value.strip():
                value = value.strip()
                if value.startswith("REPLACE_WITH_"):
                    raise QuoteCheckError(f"Configure {key} in the local .env before connecting.")
                return value
    if not allow_prompt:
        raise QuoteCheckError(f"Configure {key} in the local .env before connecting.")
    return secret(prompt)

def read_rest_depth(client, instrument):
    quotes = client.quotes(
        instrument_tokens=[{"exchange_segment": "nse_cm", "instrument_token": instrument}],
        quote_type="all",
    )
    if isinstance(quotes, dict):
        message = quotes.get("message")
        if isinstance(message, str) and "consumer key" in message.lower() and "invalid" in message.lower():
            raise QuoteCheckError("Kotak rejected the API token as invalid.")
        if isinstance(message, str) and message.strip():
            raise QuoteCheckError(f"Kotak returned an error instead of a quote: {message}")
        raise QuoteCheckError("Kotak returned an error instead of a quote.")
    if not isinstance(quotes, list) or not quotes:
        raise QuoteCheckError("No quote returned.")
    quote = quotes[0]
    if (len(quotes) != 1 or str(quote.get("exchange_token", instrument)) != str(instrument)
            or quote.get("exchange_segment", "nse_cm") != "nse_cm"):
        raise QuoteCheckError("Kotak returned an unexpected quote instrument.")
    update = int(quote["lstup_time"])
    if update <= 0:
        raise QuoteCheckError("Quote has no update timestamp.")
    updated_at = datetime.fromtimestamp(update, tz=timezone.utc)
    depth = quote["depth"]

    def levels(side):
        for row in depth[side]:
            price, size = Decimal(row["price"]), int(row["quantity"])
            if price.is_finite() and price > 0 and size > 0:
                yield price, size

    bid = max(levels("buy"), default=None)
    ask = min(levels("sell"), default=None)
    if bid is None or ask is None:
        raise QuoteCheckError("Quote has no usable bid or ask depth.")
    if bid[0] > ask[0]:
        raise QuoteCheckError("Quote bid exceeds ask.")
    return updated_at, bid, ask


def check_rest_depth(client, instrument):
    updated_at, bid, ask = read_rest_depth(client, instrument)
    print(f"Quote updated {updated_at.isoformat()} | bid {bid[0]} x {bid[1]} | ask {ask[0]} x {ask[1]}")

def show_holdings(client):
    response = client.holdings()
    rows = response.get("data") if isinstance(response, dict) else None
    if not isinstance(rows, list):
        raise QuoteCheckError("Kotak did not return a holdings list.")
    if not rows:
        print("Holdings request succeeded. No holdings returned.")
        return

    holdings = []
    for row in rows:
        if not isinstance(row, dict):
            raise QuoteCheckError("Kotak returned an unexpected holding format.")
        symbol = row.get("displaySymbol") or row.get("commonScripCode")
        quantity = row.get("quantity")
        if not isinstance(symbol, str) or not symbol.isprintable() or type(quantity) is not int:
            raise QuoteCheckError("Kotak returned an unexpected holding format.")
        holdings.append((symbol, quantity))

    print("Kotak holdings")
    for symbol, quantity in holdings:
        print(f"{symbol}: {quantity} shares")

async def sample_depth(client, token, message_type, *, snapshot=False, record=None):
    previous = None
    samples = 0
    depth_timestamp_observed = False
    async with client.create_websocket() as feed:
        if record:
            record("Market-data WebSocket authenticated.")
        if snapshot:
            await feed.snapshot([token], intent="depth")
        else:
            await feed.subscribe_depth([token])
        if record:
            record("Depth snapshot requested." if snapshot else "Depth stream requested.")
        async for message in feed:
            if not isinstance(message, message_type) or not message.buy or not message.sell:
                continue
            bid = max(message.buy, key=lambda row: row.price)
            ask = min(message.sell, key=lambda row: row.price)
            if not message.last_update_time or not 0 < bid.price <= ask.price:
                continue
            sample = (message.last_update_time, message.last_trade_time,
                      bid.price, bid.quantity, ask.price, ask.quantity)
            if sample == previous:
                continue
            if (not depth_timestamp_observed and previous and sample[0] > previous[0]
                    and sample[1] > 0 and sample[1] == previous[1] and sample[2:] != previous[2:]):
                evidence = "Quote update time advanced with a depth change and unchanged last trade time."
                print(evidence, flush=True)
                if record:
                    record(evidence)
                depth_timestamp_observed = True
            previous = sample
            received = datetime.now(timezone.utc).isoformat()
            print(f"Received {received} | update={sample[0]} trade={sample[1]} | "
                  f"bid {bid.price} x {bid.quantity} | ask {ask.price} x {ask.quantity}", flush=True)
            samples += 1
            if snapshot or samples == 10:
                return
    if samples == 0:
        raise RuntimeError("Feed closed without usable depth")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instrument", default="11536", help="NSE cash-market instrument token")
    mode_options = parser.add_mutually_exclusive_group()
    mode_options.add_argument("--stream", action="store_true", help="Use the WebSocket with TOTP and MPIN")
    mode_options.add_argument("--snapshot", action="store_true", help="Request one depth snapshot over the WebSocket")
    mode_options.add_argument("--holdings", action="store_true", help="Read current Kotak holdings")
    mode_options.add_argument("--paper-feed", action="store_true", help="Publish live depth for paper simulation")
    parser.add_argument("--config", type=Path, help="Paper config for --paper-feed")
    parser.add_argument("--instruments", type=Path, help="NSE cash token-to-symbol JSON for --paper-feed")
    parser.add_argument("--output", type=Path, help="Quote snapshot path for --paper-feed")
    parser.add_argument("--feed-seconds", type=int, default=300, help="Paper-feed duration after login")
    args = parser.parse_args()
    if args.paper_feed and (not all((args.config, args.instruments, args.output)) or args.feed_seconds < 1):
        parser.error("--paper-feed requires --config, --instruments, --output, and a positive --feed-seconds")
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    mode = "REST"
    if args.holdings:
        mode = "Holdings"
    elif args.paper_feed:
        mode = "Paper feed"
    elif args.stream or args.snapshot:
        mode = "WebSocket"
    stage = "SDK setup"

    def record(message):
        with LOG_PATH.open("a", encoding="utf-8") as log:
            log.write(f"{datetime.now(timezone.utc).isoformat()} [{mode}] {stage}: {message}\n")

    def fail(message):
        record(message)
        parser.exit(1, f"{message}\nLog: {LOG_PATH}\n")

    record("Quote check started.")

    os.environ["NEO_LOG_LEVEL"] = "NOLOG"
    os.environ["NEO_LOG_FILE_ENABLED"] = "false"
    logging.disable(logging.CRITICAL)
    try:
        from neo_api_client import NeoAPI
        from neo_api_client.websocket.feed import SFeedScrip, WsToken
    except ImportError:
        fail("Install the Kotak SDK with pip install kotakneoapi==3.0.13.")


    try:
        if args.paper_feed:
            from kotak_paper_feed import create_publisher, run_depth_feed

            stage = "Paper feed configuration"
            publisher = create_publisher(args.config, args.instruments, args.output)
            publisher.disconnect(received_at=datetime.now(timezone.utc))
        stage = "Token setup"
        key = local_credential("NEO_CONSUMER_KEY", "Kotak replacement API token: ")
        suffix = key[-4:] if len(key) >= 16 else "[hidden]"
        record(f"Token loaded (length={len(key)}, suffix={suffix}).")
        client = NeoAPI(consumer_key=key, environment="prod")
        if mode == "REST":
            stage = "Quote request"
            check_rest_depth(client, args.instrument)
            record("Usable quote returned.")
            return
        stage = "TOTP login"
        mobile = local_credential("NEO_MOBILE_NUMBER", "Registered mobile number with country code: ")
        ucc = local_credential("NEO_UCC", "Kotak UCC: ")
        login = client.totp_login(mobile_number=mobile, ucc=ucc, totp=secret("Current authenticator code: "))
        if login.get("data", {}).get("status") != "success":
            fail("Kotak rejected the TOTP login.")
        stage = "MPIN validation"
        mpin = local_credential("NEO_MPIN", "Kotak MPIN: ")
        validation = client.totp_validate(mpin=mpin)
        if validation.get("data", {}).get("status") != "success":
            fail("Kotak rejected MPIN validation.")
        if args.holdings:
            stage = "Holdings request"
            show_holdings(client)
            record("Holdings request succeeded.")
            return
        if args.paper_feed:
            stage = "Paper depth feed"
            try:
                asyncio.run(asyncio.wait_for(
                    run_depth_feed(client, publisher, WsToken, SFeedScrip, record=record),
                    timeout=args.feed_seconds,
                ))
            except asyncio.TimeoutError:
                if not publisher.last_published:
                    fail("Paper feed ended without a fresh complete snapshot.")
                record("Paper feed duration elapsed.")
                print("Paper feed ended. See the log for snapshot status.")
                return
            fail("Kotak closed the paper feed before the requested duration.")
        stage = "Depth subscription"
        print("Waiting for NSE market depth for up to 60 seconds.", flush=True)
        asyncio.run(asyncio.wait_for(
            sample_depth(client, WsToken("nse_cm", args.instrument), SFeedScrip,
                         snapshot=args.snapshot, record=record), timeout=60
        ))
        record("Depth sample finished.")
    except TimeoutError:
        fail("Sample window ended. Review any rows above, or retry during market hours.")
    except (KeyboardInterrupt, EOFError, GetPassWarning):
        fail("Credential entry cancelled or masked input unavailable.")
    except QuoteCheckError as exc:
        fail(str(exc))
    except Exception as exc:
        fail(f"Kotak quote check stopped ({type(exc).__name__}).")


if __name__ == "__main__":
    main()
