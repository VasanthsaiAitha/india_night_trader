"""Price calculations shared by signal implementations."""

from decimal import Decimal, ROUND_HALF_UP

from backend.market_data.cache import Candle


def _round_paise(value: float) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _typical_price_paise(candle: Candle) -> float:
    return (candle.high + candle.low + candle.close) / 3.0

