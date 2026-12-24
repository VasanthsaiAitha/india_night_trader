"""Compatibility entry point for backend.backtesting.comparison."""

if __name__ == "__main__":
    from runpy import run_module

    run_module("backend.backtesting.comparison", run_name="__main__", alter_sys=True)
else:
    import sys

    from backend.backtesting import comparison as _implementation

    sys.modules[__name__] = _implementation
