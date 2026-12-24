"""Compatibility entry point for backend.market_data.screening."""

if __name__ == "__main__":
    from runpy import run_module

    run_module("backend.market_data.screening", run_name="__main__", alter_sys=True)
else:
    import sys

    from backend.market_data import screening as _implementation

    sys.modules[__name__] = _implementation
