"""Self-update from GitHub Releases.

Each release carries two assets:
  ProspectLeadFinder-windows.zip  - the built .exe folder (used by the .exe install)
  ProspectLeadFinder-source.zip   - the Python source (used by the START HERE / Python install)
The app checks the latest release on startup, downloads the matching asset,
and hands off to a tiny batch script that waits for the app to close, copies
the new files over the old ones (never touching the data folder), and
restarts the app."""
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import requests

from . import __version__, config

API = os.environ.get("LEADFINDER_UPDATE_API", "https://api.github.com")
EXE_ASSET = "ProspectLeadFinder-windows.zip"
SRC_ASSET = "ProspectLeadFinder-source.zip"


def _ver(s):
    return tuple(int(x) for x in re.findall(r"\d+", s or "")[:3]) or (0,)


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def check(repo: str, current: str = __version__, timeout=15):
    """Return dict(version, url, notes, asset) if a newer release exists, else None."""
    if not repo or "/" not in repo:
        return None
    r = requests.get(f"{API}/repos/{repo}/releases/latest", timeout=timeout,
                     headers={"Accept": "application/vnd.github+json", "User-Agent": "ProspectLeadFinder-updater"})
    if r.status_code == 404:
        return None
    r.raise_for_status()
    rel = r.json()
    tag = rel.get("tag_name", "")
    if _ver(tag) <= _ver(current):
        return None
    want = EXE_ASSET if is_frozen() else SRC_ASSET
    asset = next((a for a in rel.get("assets", []) if a.get("name") == want), None)
    if not asset:
        return None
    return {"version": tag.lstrip("v"), "url": asset["browser_download_url"], "notes": rel.get("body") or "",
            "asset": want}


def download_and_stage(info, progress=None) -> Path:
    """Download the release zip and extract it; return the folder holding the new app files."""
    work = Path(tempfile.mkdtemp(prefix="plf_update_"))
    zpath = work / info["asset"]
    with requests.get(info["url"], stream=True, timeout=60,
                      headers={"User-Agent": "ProspectLeadFinder-updater"}) as r:
        r.raise_for_status()
        total, got = int(r.headers.get("Content-Length") or 0), 0
        with open(zpath, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
                got += len(chunk)
                if progress:
                    progress(got, total)
    stage = work / "new"
    with zipfile.ZipFile(zpath) as z:
        for m in z.namelist():  # refuse paths that escape the folder
            if m.startswith("/") or ".." in Path(m).parts:
                raise ValueError(f"unsafe path in update: {m}")
        z.extractall(stage)
    root = stage
    while True:  # step into a single wrapping folder, e.g. ProspectLeadFinder/
        kids = [k for k in root.iterdir()]
        if len(kids) == 1 and kids[0].is_dir():
            root = kids[0]
        else:
            break
    marker = "ProspectLeadFinder.exe" if is_frozen() else "main.py"
    if not (root / marker).exists():
        raise ValueError(f"update package doesn't contain {marker}")
    return root


def apply_and_restart(new_root: Path):
    """Write the swap script, launch it, and let the caller exit the app."""
    install = config.INSTALL_DIR
    if is_frozen():
        relaunch = f'start "" "{install}\\ProspectLeadFinder.exe"'
        pip = ""
    else:
        relaunch = f'start "" "{install}\\.venv\\Scripts\\pythonw.exe" "{install}\\main.py"'
        pip = f'"{install}\\.venv\\Scripts\\python.exe" -m pip install -q -r "{install}\\requirements.txt"'
    pid = os.getpid()
    script = Path(tempfile.gettempdir()) / f"plf_update_{pid}.bat"
    script.write_text("\r\n".join([
        "@echo off",
        "title Updating Prospect Lead Finder",
        "echo Updating Prospect Lead Finder - please wait...",
        ":wait",
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul',
        "if not errorlevel 1 (timeout /t 1 /nobreak >nul & goto wait)",
        f'robocopy "{new_root}" "{install}" /E /XD data .venv /R:5 /W:2 /NFL /NDL /NJH /NJS >nul',
        "if %errorlevel% GEQ 8 (echo Update copy failed. Your data is untouched. & pause & exit /b 1)",
        pip,
        relaunch,
        'del "%~f0"',
    ]) + "\r\n", encoding="utf-8")
    if sys.platform == "win32":
        subprocess.Popen(["cmd", "/c", str(script)], creationflags=0x00000010)  # CREATE_NEW_CONSOLE
    return script
