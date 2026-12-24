"""Compatibility entry point for backend.backtesting.historical_opening_range."""

if __name__ == "__main__":
    from runpy import run_module

    run_module("backend.backtesting.historical_opening_range", run_name="__main__", alter_sys=True)
else:
    import sys

    from backend.backtesting import historical_opening_range as _implementation

    sys.modules[__name__] = _implementation
