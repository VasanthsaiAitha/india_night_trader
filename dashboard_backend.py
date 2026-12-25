"""Compatibility entry point for backend.api.dashboard."""

import sys

from backend.api import dashboard as _implementation

sys.modules[__name__] = _implementation
