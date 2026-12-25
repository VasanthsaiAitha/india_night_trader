"""Compatibility entry point for backend.execution.paper.controller."""

import sys

from backend.execution.paper import controller as _implementation

sys.modules[__name__] = _implementation
