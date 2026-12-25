"""Compatibility entry point for backend.accounting.charges."""

if __name__ == "__main__":
    import argparse

    from backend.accounting.charges import record_statement_charges
    from backend.persistence.live_journal import Journal

    parser = argparse.ArgumentParser(description="Reconcile the supervised CNC pair against local statements.")
    for field in ("buy-fill", "sell-fill", "buy-note", "sell-note", "ledger-extra", "ledger-net"):
        parser.add_argument("--" + field, required=True)
    args = parser.parse_args()
    try:
        record_statement_charges(Journal(), **vars(args))
    except ValueError as exc:
        parser.error(str(exc))
    print("Recorded the reconciled CNC charges.")
else:
    import sys

    from backend.accounting import charges as _implementation

    sys.modules[__name__] = _implementation
