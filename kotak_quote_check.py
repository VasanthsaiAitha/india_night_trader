"""Compatibility entry point for backend.brokers.kotak.quotes."""

if __name__ == "__main__":
    from runpy import run_module

    run_module("backend.brokers.kotak.quotes", run_name="__main__", alter_sys=True)
else:
    import sys

    from backend.brokers.kotak import quotes as _implementation

    sys.modules[__name__] = _implementation
