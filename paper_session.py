"""Compatibility entry point for backend.execution.paper.session."""

import sys

from backend.execution.paper import session as _implementation

sys.modules[__name__] = _implementation
