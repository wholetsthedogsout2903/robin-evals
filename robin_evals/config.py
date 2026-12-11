"""Where things are. Everything can be overridden by environment variables."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROBIN_DIR = Path(os.environ.get("ROBIN_MAIN_DIR", ROOT.parent / "robin-main"))
ROBIN_DB = Path(os.environ.get("ROBIN_DB", ROBIN_DIR / "data" / "bta.sqlite3"))
ROBIN_URL = os.environ.get("ROBIN_URL", "http://localhost:8000")      # for links to run pages
ROBIN_SCREENSHOTS = Path(os.environ.get("ROBIN_SCREENSHOTS", ROBIN_DIR / "data" / "screenshots"))  # read-only
DATA_DIR = Path(os.environ.get("ROBIN_EVALS_DATA", ROOT / "data"))   # real run data: outside git
RESULTS_DB = Path(os.environ.get("ROBIN_EVALS_DB", DATA_DIR / "results.sqlite3"))
MASTERS_DIR = ROOT / "masters"   # every case for an area, e.g. property_management.yaml
SUITES_DIR = ROOT / "suites"     # named picks of cases from a master
RUN_USER = os.environ.get("ROBIN_EVALS_USER", "admin")                # the robin-main user the runs are started as
RUN_TIMEOUT = int(os.environ.get("ROBIN_EVALS_RUN_TIMEOUT", "3600"))  # seconds per run, unless the case sets one
