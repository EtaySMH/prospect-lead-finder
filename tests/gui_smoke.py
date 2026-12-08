"""Drives the real GUI under a virtual display: presses SEARCH, waits for the
worker, exports all four CSVs through the export buttons' code path, and
screenshots each tab. Usage: xvfb-run python tests/gui_smoke.py OUTDIR"""
import functools
import http.server
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp())
OUT.mkdir(parents=True, exist_ok=True)
os.environ["LEADFINDER_HOME"] = str(OUT / "data")
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
sys.path.insert(0, str(ROOT))

handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIX / "site"))
handler.log_message = lambda *a: None
httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"
shutil.copy(FIX / "dbpr_re_sample.csv", FIX / "site" / "RE_rgn_test.csv")

from tkinter import filedialog, messagebox  # noqa: E402
from leadfinder import gui  # noqa: E402

messagebox.showinfo = lambda *a, **k: None
messagebox.askyesno = lambda *a, **k: False
app = gui.App()
app.settings["min_delay_seconds"] = 0
app.src_cfg[:] = [
    {"id": "fl_dbpr_test", "name": "FL Realtors - test file", "type": "fl_dbpr", "group": "South Florida", "enabled": True, "state": "FL",
     "params": {"urls": [base + "/RE_rgn_test.csv"], "layout": "real_estate"}},
    {"id": "web_roster", "name": "Brokerage websites", "type": "website_roster", "group": "Phone enrichment", "enabled": True, "state": "*",
     "params": {"start_urls": [base + "/index.html"], "category": "Realtor / Real Estate Agent", "state": "FL"}},
    {"id": "provider_csv", "name": "Provider CSV", "type": "csv_import", "group": "Imports", "enabled": True, "state": "*",
     "params": {"path": str(FIX / "provider_sample.csv"), "is_provider": True, "phone_type_verified": True}},
]
app.src_cfg.append({"id": "od_ny", "name": "NY realtors", "type": "open_data", "state": "NY", "enabled": True, "params": {}})
app.state_vars["NY"].set(False)
app.load_sources()


def shot(name):
    app.update(); time.sleep(0.4); app.update()
    subprocess.run(["import", "-window", "root", str(OUT / f"{name}.png")], check=True)


def pump(seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.update(); time.sleep(0.05)


shot("01_empty_dashboard")
app.btn_search.invoke()                      # the real SEARCH button
pump(1)
while app.worker.is_alive():
    pump(0.3)
pump(1.5)
app.db.import_suppression("federal_dnc", (FIX / "dnc_sample.txt").read_text().split(), "dnc_sample.txt")
app.refresh_all()
shot("02_dashboard_after_search")

for kind in ("qualified", "text_ready", "discovery", "rejected"):
    filedialog.asksaveasfilename = lambda kind=kind, **k: str(OUT / f"{kind}.csv")
    app.export(kind)                          # same handler the DOWNLOAD buttons call

for i, name in [(1, "03_prospects"), (2, "04_rejected"), (3, "05_sources"), (4, "06_consent_dnc"), (5, "07_history"), (6, "08_settings")]:
    app.nb.select(i)
    if i == 1:
        first = app.tv.get_children()[0]
        app.tv.selection_set(first); app._show_detail()
    shot(name)

print("STATS", app.db.stats())
print("LOG", app.logbox.get("1.0", "end")[-1500:])
app._on_close()
(FIX / "site" / "RE_rgn_test.csv").unlink(missing_ok=True)
httpd.shutdown()
