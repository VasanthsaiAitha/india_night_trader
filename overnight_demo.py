"""Compatibility entry point for scripts.utilities.overnight_demo."""

if __name__ == "__main__":
    from runpy import run_module

    run_module("scripts.utilities.overnight_demo", run_name="__main__", alter_sys=True)
else:
    import sys

    from scripts.utilities import overnight_demo as _implementation

    sys.modules[__name__] = _implementation
