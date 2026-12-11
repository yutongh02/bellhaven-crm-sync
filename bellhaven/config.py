"""Central configuration. Everything can be overridden with environment variables."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Minimal .env loader (no extra dependency). Real env vars win.
_env = ROOT / ".env"
if _env.exists():
    for _line in _env.read_text().splitlines():
        if "=" in _line and not _line.lstrip().startswith("#"):
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())

BASE_URL = os.environ.get(
    "BELLHAVEN_BASE_URL", "https://analyst-assessment-production.up.railway.app"
).rstrip("/")
API_BASE = f"{BASE_URL}/api/v1"

# Personal sandbox token. Read from env so it never has to live in the repo.
TOKEN = os.environ.get("BELLHAVEN_TOKEN", "")

DB_PATH = Path(os.environ.get("BELLHAVEN_DB", ROOT / "data" / "sync.db"))

# Name of the parent account we reconcile against.
PARENT_NAME = "Bellhaven Senior Living"

# Safety valve: abort a run if the scrape returns far fewer locations than the
# last successful run (site redesign / scraper breakage), so we never propose a
# wave of "location disappeared" changes because of our own bug.
MIN_LOCATIONS_ABSOLUTE = 10
MIN_LOCATIONS_RATIO = 0.8

NOTE_TAG = "bellhaven-sync"
