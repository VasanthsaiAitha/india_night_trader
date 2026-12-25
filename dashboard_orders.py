"""Compatibility entry point for backend.api.orders."""

import sys

from backend.api import orders as _implementation

sys.modules[__name__] = _implementation
