"""Compatibility entry point for backend.risk.margin_preview."""

import sys

from backend.risk import margin_preview as _implementation

sys.modules[__name__] = _implementation
