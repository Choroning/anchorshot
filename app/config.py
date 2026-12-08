"""Runtime configuration. Paths are resolved relative to the project root."""
from __future__ import annotations

import os
import secrets
from datetime import timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("ANCHORSHOT_DATA", ROOT / "data"))
FILES_DIR = DATA_DIR / "files"
PKI_DIR = DATA_DIR / "pki"
DB_PATH = DATA_DIR / "anchorshot.db"
WEB_DIR = ROOT / "web"

KST = timezone(timedelta(hours=9))

# Public base URL used in links/QR codes (set when deployed or tunneled)
PUBLIC_BASE_URL = (os.environ.get("ANCHORSHOT_BASE_URL") or os.environ.get("RENDER_EXTERNAL_URL")
                   or "http://127.0.0.1:8000").rstrip("/")
PUBLIC_MODE = os.environ.get("ANCHORSHOT_PUBLIC", "0") == "1" or os.environ.get("RENDER") == "true"
INVITE_CODE = os.environ.get("ANCHORSHOT_INVITE_CODE", "")
SESSION_SECRET = os.environ.get("ANCHORSHOT_SESSION_SECRET") or secrets.token_hex(32)
MAX_IMAGE_PIXELS = 16_000_000
MAX_TIPS = 150
MAX_TOTAL_BYTES = 128 * 1024 * 1024

# Desk login (demo). Real deployments use SSO per newsroom.
DESK_PASSCODE = os.environ.get("ANCHORSHOT_DESK_PASSCODE", "21jo")

# OpenTimestamps calendars (free, no account). Disable with ANCHORSHOT_OTS=0
OTS_ENABLED = os.environ.get("ANCHORSHOT_OTS", "1") != "0"
OTS_CALENDARS = [
    "https://a.pool.opentimestamps.org",
    "https://b.pool.opentimestamps.org",
    "https://alice.btc.calendar.opentimestamps.org",
]

MAX_UPLOAD_BYTES = 8 * 1024 * 1024

for d in (DATA_DIR, FILES_DIR, PKI_DIR):
    d.mkdir(parents=True, exist_ok=True)
