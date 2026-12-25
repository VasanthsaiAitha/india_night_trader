"""Compatibility entry point for backend.market_data.discovery."""

import sys

from backend.market_data import discovery as _implementation

sys.modules[__name__] = _implementation
