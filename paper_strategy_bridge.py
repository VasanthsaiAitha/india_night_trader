"""Compatibility entry point for backend.execution.paper.strategy_bridge."""

import sys

from backend.execution.paper import strategy_bridge as _implementation

sys.modules[__name__] = _implementation
