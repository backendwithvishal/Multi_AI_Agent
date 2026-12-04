"""Manual CLI entrypoint for TripMate DB & Redis preflight checks.

Usage:
    python scripts/db_preflight.py
    docker compose exec app python scripts/db_preflight.py
"""

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tripmate.database.preflight import main

if __name__ == "__main__":
    raise SystemExit(main())
