"""Integer paise conversion for market data and PAPER execution."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def paise(value):
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("Invalid rupee amount") from exc
    if not result.is_finite() or result < 0 or result > Decimal("1000000000"):
        raise ValueError("Amounts must be finite, nonnegative, and at most INR 1 billion")
    return int((result * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
