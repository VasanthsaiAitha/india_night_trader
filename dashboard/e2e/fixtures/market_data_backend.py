"""Start the browser fixture API with a synthetic, isolated market data pilot."""

import os
from pathlib import Path
import sys

import uvicorn

from tests.test_provider_integration import seed_pilot


def main():
    database = Path(os.environ["NIGHT_TRADER_MARKET_DATA_PILOT_DB"])
    seed_pilot(database, database.parent / "capture")
    uvicorn.run("report_api:app", host="127.0.0.1", port=int(sys.argv[1]))


if __name__ == "__main__":
    main()
