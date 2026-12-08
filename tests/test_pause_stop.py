import csv, os, sys, tempfile, threading, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("LEADFINDER_HOME", tempfile.mkdtemp())
from leadfinder.db import Database
from leadfinder.engine import run_sources
from leadfinder.fetcher import Control


class PauseStop(unittest.TestCase):
    def test_pause_then_stop(self):
        d = Path(tempfile.mkdtemp())
        with open(d / "big.csv", "w", newline="") as f:
            w = csv.writer(f)
            for i in range(30000):
                w.writerow(["25", "2501 Real Estate Broker or Sales", f"LAST{chr(65+i%26)}{chr(65+i//26%26)}{chr(65+i//676%26)}, ANNA", "",
                            "SL Sales Associate", "", "", "", "MIAMI", "FL", "33101", "23", "Dade", str(i), "Current", "Active",
                            "", "", "", f"SL{i}", "", "", ""])
        db, ctl, out = Database(d / "t.db"), Control(), {}
        t = threading.Thread(target=lambda: out.update(run_sources(db, [{"id": "b", "name": "b", "type": "fl_dbpr",
                             "params": {"local_file": str(d / "big.csv")}}], {"min_delay_seconds": 0}, ctl, emit=lambda m: None)))
        t.start(); time.sleep(0.5)
        ctl.pause(); time.sleep(0.3)
        n1 = db.q("SELECT COUNT(*) c FROM runs WHERE status='running'")[0]["c"]
        c1 = Database(d / "t.db").q("SELECT COUNT(*) c FROM prospects")[0]["c"]
        time.sleep(0.6)
        c2 = Database(d / "t.db").q("SELECT COUNT(*) c FROM prospects")[0]["c"]
        self.assertEqual(c1, c2, "no progress while paused")
        ctl.resume(); time.sleep(0.2); ctl.stop(); t.join(10)
        self.assertFalse(t.is_alive())
        self.assertEqual(n1, 1)
        self.assertLess(out["fetched"], 30000)
        self.assertEqual(db.q("SELECT status FROM runs")[0]["status"], "stopped")


if __name__ == "__main__":
    unittest.main()
