"""Compatibility entry point for backend.market_data.live_feed."""

import sys

from backend.market_data import live_feed as _implementation

sys.modules[__name__] = _implementation
