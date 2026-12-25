"""Compatibility entry point for scripts.diagnostics.trace_historical_candles."""

if __name__ == "__main__":
    from runpy import run_module

    run_module("scripts.diagnostics.trace_historical_candles", run_name="__main__", alter_sys=True)
else:
    import sys

    from scripts.diagnostics import trace_historical_candles as _implementation

    sys.modules[__name__] = _implementation
