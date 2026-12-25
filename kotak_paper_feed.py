"""Compatibility entry point for backend.brokers.kotak.paper_feed."""

import sys

from backend.brokers.kotak import paper_feed as _implementation

sys.modules[__name__] = _implementation
