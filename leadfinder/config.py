"""Paths and user settings. All data lives next to the app in ./data unless
LEADFINDER_HOME is set, so the app runs from a ZIP folder with no installer."""
import json
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

import sys

if getattr(sys, "frozen", False):          # running as the built .exe
    APP_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    INSTALL_DIR = Path(sys.executable).parent
else:
    APP_DIR = Path(__file__).resolve().parent.parent
    INSTALL_DIR = APP_DIR
HOME = Path(os.environ.get("LEADFINDER_HOME", INSTALL_DIR / "data"))
DB_PATH = HOME / "leadfinder.db"
BACKUP_DIR = HOME / "backups"
EXPORT_DIR = HOME / "exports"
LOG_DIR = HOME / "logs"
CACHE_DIR = HOME / "cache"
SETTINGS_PATH = HOME / "settings.json"
SOURCES_PATH = HOME / "sources.json"
DEFAULT_SOURCES_PATH = APP_DIR / "config" / "sources.default.json"

DEFAULT_SETTINGS = {
    # Identify yourself to websites (good-citizen crawling). Put a real email here.
    "user_agent": "ProspectLeadFinder/1.0 (+contact: set-your-email@example.com)",
    "min_delay_seconds": 3.0,          # minimum delay between requests to one host
    "request_timeout": 30,
    "max_pages_per_site": 40,
    "export_phone_format": "10digit",  # 10digit | e164 | pretty
    "require_dnc_scrub_days": 31,      # Text-Ready needs a DNC list imported within N days (0 = off)
    "auto_backup_keep": 14,
    "twilio_account_sid": "",          # optional paid line-type lookup
    "twilio_auth_token": "",
    "auto_mobile_check": True,         # after each search, check line type of new numbers (needs Twilio)
    "mobile_check_limit": 500,         # max lookups per search (cost control)
    "require_mobile": False,           # True = unknown line types don't qualify (OnlySales checks textability anyway)
    "require_carrier_mobile": False,   # True = only carrier-verified mobiles qualify (ignore "Cell:" labels)
    "auto_search_hours": 0,            # run SEARCH automatically every N hours while the app is open (0 = off)
    "update_repo": "",                 # GitHub "owner/repo" that publishes releases; app updates itself from it
    "auto_update_check": True,
    "selected_states": ["FL"],         # states turned on with the state toggles
}


def ensure_dirs():
    for d in (HOME, BACKUP_DIR, EXPORT_DIR, LOG_DIR, CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)


def load_settings() -> dict:
    ensure_dirs()
    s = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            s.update(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
        except Exception:
            logging.getLogger(__name__).exception("settings.json unreadable; using defaults")
    else:
        save_settings(s)
    channel = APP_DIR / "config" / "update_channel.txt"
    if not s.get("update_repo") and channel.exists():
        s["update_repo"] = channel.read_text(encoding="utf-8").strip()
    return s


def save_settings(s: dict):
    ensure_dirs()
    SETTINGS_PATH.write_text(json.dumps(s, indent=2), encoding="utf-8")


def load_sources_config() -> list:
    """Your source list. Built-in sources added in newer versions are merged in
    (by id) without changing anything you've edited."""
    ensure_dirs()
    defaults = json.loads(DEFAULT_SOURCES_PATH.read_text(encoding="utf-8"))
    if not SOURCES_PATH.exists():
        SOURCES_PATH.write_text(json.dumps(defaults, indent=2), encoding="utf-8")
        return defaults
    mine = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
    have = {s.get("id") for s in mine}
    changed = False
    for s in mine:  # older configs: tag sources with a state
        if "state" not in s:
            s["state"] = "FL" if s.get("type") == "fl_dbpr" else (s.get("params", {}).get("state") or "*")
            changed = True
    for d in defaults:
        if d.get("id") not in have:
            mine.append(d)
            changed = True
    if changed:
        save_sources_config(mine)
    return mine


def save_sources_config(cfg: list):
    SOURCES_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def setup_logging():
    ensure_dirs()
    root = logging.getLogger()
    if any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        return
    root.setLevel(logging.INFO)
    fh = RotatingFileHandler(LOG_DIR / "leadfinder.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(fh)
