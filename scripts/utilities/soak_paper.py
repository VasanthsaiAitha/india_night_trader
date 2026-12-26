"""Run the isolated PAPER fixture across a configurable wall-clock interval."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.test_paper_full_day_regimes import MATRIX, play_day


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=22500,
                        help="Target wall time. Use 900 for smoke or 3600 for stability.")
    parser.add_argument("--symbols", type=int, choices=range(1, 21), default=5)
    parser.add_argument("--mode", choices=("shared", "independent"), default="independent")
    parser.add_argument("--regime", choices=MATRIX, default="failed_breakout")
    args = parser.parse_args()
    if args.seconds < 0:
        parser.error("--seconds must be nonnegative")
    with TemporaryDirectory(prefix="paper-soak-") as folder:
        _, metrics = play_day(
            Path(folder), args.regime, symbols=args.symbols, profile=True,
            wall_seconds=args.seconds, evaluation_mode=args.mode,
        )
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
