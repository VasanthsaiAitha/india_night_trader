"""Bridge Kotak NSE market depth to the paper engine's snapshot file."""

import json
from datetime import datetime

from backend.core.market_time import UTC
from backend.core.money import paise
from backend.execution.paper.engine import validate_config
from backend.market_data.quote_adapter import QuoteBatchPublisher


def create_publisher(config_path, instruments_path, output):
    if output.resolve() in {config_path.resolve(), instruments_path.resolve()}:
        raise ValueError("Choose a separate snapshot output path.")
    config = validate_config(json.loads(config_path.read_text(encoding="utf-8")))
    if config["data_label"] != "external":
        raise ValueError("The paper config must use external quotes.")
    instruments = json.loads(instruments_path.read_text(encoding="utf-8"))
    if (not isinstance(instruments, dict) or
            any(not token.isascii() or not token.isdecimal() or not isinstance(symbol, str)
                for token, symbol in instruments.items()) or
            sorted(instruments.values()) != sorted(config["rules"])):
        raise ValueError("Map one NSE cash instrument token to each configured symbol.")
    return QuoteBatchPublisher(instruments, output, max_quote_age_seconds=config["max_quote_age_seconds"])


def normalize_depth(message):
    """Use the SDK's Unix-second book update time, independent of last trade."""
    source = message.last_update_time
    if type(source) is not int or not 0 < source <= 253402300799:
        return None
    bids = [row for row in message.buy if row.quantity > 0 and paise(row.price) > 0]
    asks = [row for row in message.sell if row.quantity > 0 and paise(row.price) > 0]
    if not bids or not asks:
        return None
    bid = max(bids, key=lambda row: row.price)
    ask = min(asks, key=lambda row: row.price)
    if bid.price > ask.price:
        return None
    return {
        "instrument_id": str(message.instrument_token),
        "timestamp": datetime.fromtimestamp(source, UTC).isoformat(),
        "bid": bid.price,
        "ask": ask.price,
        "bid_size": bid.quantity,
        "ask_size": ask.quantity,
    }


async def run_depth_feed(client, publisher, token_type, message_type, *, record, now=None):
    """Publish complete fresh snapshots until the connection closes or is stopped."""
    if now is None:
        now = lambda: datetime.now(UTC)
    tokens = [token_type("nse_cm", instrument) for instrument in publisher.instruments]
    publisher.disconnect(received_at=now())

    # Let the paper reader see a disconnect before any new session can supply data.
    async with client.create_websocket(max_reconnect_attempts=0) as feed:
        try:
            await feed.subscribe_depth(tokens)
            record(f"Depth requested for {len(tokens)} instruments.")
            published = 0
            async for message in feed:
                received_at = now()
                if not isinstance(message, message_type) or message.exchange_segment != "nse_cm":
                    continue
                try:
                    quote = normalize_depth(message)
                except (TypeError, ValueError, OverflowError):
                    continue
                if quote is None:
                    continue
                try:
                    snapshot = publisher.receive(quote, received_at=received_at)
                except PermissionError as exc:
                    operation = "replacement" if exc.filename2 else "file access"
                    record(f"Snapshot {operation} denied (Windows error {getattr(exc, 'winerror', None)}).")
                    raise
                if snapshot:
                    published += 1
                    if published == 1:
                        record("First fresh complete paper snapshot published.")
        finally:
            try:
                publisher.disconnect(received_at=now())
            except PermissionError as exc:
                record(f"Could not publish disconnect marker (Windows error {getattr(exc, 'winerror', None)}).")
                raise
            record("Feed closed. Published disconnect status.")
    return published
