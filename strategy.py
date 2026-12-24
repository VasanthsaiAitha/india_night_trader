"""Compatibility entry point for backend.strategies.registry."""

import sys

from backend.strategies import registry as _implementation

sys.modules[__name__] = _implementation
