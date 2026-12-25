"""Compatibility entry point for backend.main."""

import sys

from backend import main as _implementation

sys.modules[__name__] = _implementation
