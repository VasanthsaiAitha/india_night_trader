"""Breaking News Intelligence for India Night Trader.

News processing is research context only. It never places orders, never
modifies PAPER signals or strategy parameters and never imports broker code.
External news text is treated as untrusted input and is sanitized and stored
as data only.
"""

RULESET_VERSION = "news-rules-v2"
SCORE_METHOD = "deterministic_heuristic_v1"


class NewsRecordNotFound(LookupError):
    """A stored news alert, report or label target was not found."""
