"""Compatibility entry point for backend.execution.paper.engine."""

if __name__ == "__main__":
    from runpy import run_module

    run_module("backend.execution.paper.engine", run_name="__main__", alter_sys=True)
else:
    import sys

    from backend.execution.paper import engine as _implementation

    sys.modules[__name__] = _implementation
