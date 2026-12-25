"""Compatibility entry point for backend.execution.live.recovery."""

import sys

from backend.execution.live import recovery as _implementation

sys.modules[__name__] = _implementation
