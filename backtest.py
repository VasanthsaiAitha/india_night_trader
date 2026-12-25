"""Compatibility entry point for backend.backtesting.engine."""

if __name__ == "__main__":
    from runpy import run_module

    run_module("backend.backtesting.engine", run_name="__main__", alter_sys=True)
else:
    import sys

    from backend.backtesting import engine as _implementation

    sys.modules[__name__] = _implementation
