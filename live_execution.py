"""Compatibility entry point for backend.execution.live.engine."""

import sys

from backend.execution.live import engine as _implementation

sys.modules[__name__] = _implementation
