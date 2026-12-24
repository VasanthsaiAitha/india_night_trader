"""Compatibility entry point for backend.market_data.historical."""

import sys

from backend.market_data import historical as _implementation

sys.modules[__name__] = _implementation
