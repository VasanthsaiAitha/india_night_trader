"""Compatibility entry point for backend.brokers.kotak.session."""

import sys

from backend.brokers.kotak import session as _implementation

sys.modules[__name__] = _implementation
