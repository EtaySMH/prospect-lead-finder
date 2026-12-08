"""Automatic SQLite backups using the online backup API (safe while running)."""
import sqlite3
from datetime import datetime
from pathlib import Path


def backup(db_path: Path, backup_dir: Path, keep: int = 14) -> Path | None:
    if not Path(db_path).exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    dest = backup_dir / f"leadfinder_{datetime.now():%Y%m%d_%H%M%S}.db"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(dest))
    with dst:
        src.backup(dst)
    src.close(); dst.close()
    olds = sorted(backup_dir.glob("leadfinder_*.db"))
    for f in olds[:-keep] if keep > 0 else []:
        f.unlink(missing_ok=True)
    return dest


def backed_up_today(backup_dir: Path) -> bool:
    return any(backup_dir.glob(f"leadfinder_{datetime.now():%Y%m%d}_*.db"))
