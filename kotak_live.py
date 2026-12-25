"""Compatibility entry point for backend.brokers.kotak.client."""

import sys

from backend.brokers.kotak import client as _implementation

sys.modules[__name__] = _implementation
