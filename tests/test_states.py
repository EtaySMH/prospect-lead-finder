"""Open-data (any state) source and discovery, against a fake Socrata portal."""
import csv, io, json, os, sys, tempfile, threading, unittest
import http.server
from pathlib import Path
from urllib.parse import urlparse, parse_qs
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("LEADFINDER_HOME", tempfile.mkdtemp())
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"

ROWS = [  # NY-style: one combined name column, LAST FIRST order, business column, no status
    {"license_holder_name": "TSANG ALBERT", "business_name": "Plainview Realty LLC", "license_type": "Real Estate Salesperson",
     "license_number": "10401200001", "business_city": "Plainview", "business_state": "NY", "business_zip": "11803", "county": "Nassau"},
    {"license_holder_name": "KISSOON NAOMI", "business_name": "The Thompson Real Estate Team", "license_type": "Real Estate Salesperson",
     "license_number": "10401200002", "business_city": "Schenectady", "business_state": "NY", "business_zip": "12305", "county": "Schenectady"},
    {"license_holder_name": "LYNCH VERONICA W LLC", "business_name": "", "license_type": "Real Estate Branch Office",
     "license_number": "10991200003", "business_city": "Schenectady", "business_state": "NY", "business_zip": "12305", "county": ""},
    {"license_holder_name": "DANIELS BENJAMIN", "business_name": "The Thompson Real Estate Team", "license_type": "Real Estate Broker",
     "license_number": "10401200004", "business_city": "Schenectady", "business_state": "NY", "business_zip": "12305", "county": ""},
    {"license_holder_name": "ROE RICHARD", "business_name": "Roe Plumbing", "license_type": "Plumbing Contractor",
     "license_number": "10401200005", "business_city": "Albany", "business_state": "NY", "business_zip": "12207", "county": ""},
]
CT_CSV = "First Name,Middle,Last Name,Credential,Status,Phone,City,State,Zip\n" \
         "Brett,J,Siedman,Real Estate Salesperson,ACTIVE,860-555-2310,Hampton,CT,06247\n" \
         "Stephanie,L,Monk,Real Estate Salesperson,INACTIVE,,Hampton,CT,06247\n"


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path.startswith("/resource/ny01.csv"):
            rows = ROWS
            if q.get("$q"):
                rows = [r for r in rows if q["$q"][0].lower() in " ".join(r.values()).lower()]
            off, lim = int(q["$offset"][0]), int(q["$limit"][0])
            buf = io.StringIO(); w = csv.DictWriter(buf, fieldnames=list(ROWS[0])); w.writeheader(); w.writerows(rows[off:off + lim])
            body, ct = buf.getvalue().encode(), "text/csv"
        elif u.path == "/ct.csv":
            body, ct = CT_CSV.encode(), "text/csv"
        elif u.path == "/catalog":
            dom = q["domains"][0]
            body = json.dumps({"results": [
                {"resource": {"name": "Active Real Estate Salespersons and Brokers", "id": "ny01", "description": "license holders"},
                 "permalink": f"https://{dom}/d/ny01"},
                {"resource": {"name": "Lottery sales", "id": "xx99", "description": "weekly sales"}, "permalink": "x"}]}).encode()
            ct = "application/json"
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", ct); self.end_headers(); self.wfile.write(body)


class States(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def run_src(self, params):
        from leadfinder.db import Database
        from leadfinder.engine import run_sources
        from leadfinder.fetcher import Control
        db = Database(Path(tempfile.mkdtemp()) / "s.db"); log = []
        run_sources(db, [{"id": "od", "name": "od", "type": "open_data", "state": params.get("state"), "params": params}],
                    {"min_delay_seconds": 0}, Control(), emit=log.append)
        return db, log

    def test_socrata_paging_names_and_business_skip(self):
        db, log = self.run_src({"state": "NY", "domain": self.base, "dataset": "ny01", "name_order": "last_first",
                                "q": "real estate", "page_size": 2})
        people = {(r["first_name"], r["last_name"]): dict(r) for r in db.q("SELECT * FROM prospects")}
        self.assertEqual(set(people), {("Albert", "Tsang"), ("Naomi", "Kissoon"), ("Benjamin", "Daniels")}, log)
        a = people[("Albert", "Tsang")]
        self.assertEqual((a["city"], a["state"], a["zip"], a["category"]), ("Plainview", "NY", "11803", "Realtor / Real Estate Agent"))
        self.assertEqual(a["brokerage"], "Plainview Realty Llc".replace("Llc", "Llc"))
        self.assertEqual(people[("Benjamin", "Daniels")]["category"], "Real Estate Broker")
        self.assertFalse(db.q("SELECT 1 FROM prospects WHERE last_name='Roe'"))  # filtered out by q=real estate

    def test_csv_url_status_filter_and_phone(self):
        db, log = self.run_src({"state": "CT", "url": self.base + "/ct.csv", "keep_status": ["active"]})
        rows = db.q("SELECT first_name, last_name, status FROM prospects")
        self.assertEqual([(r["first_name"], r["last_name"]) for r in rows], [("Brett", "Siedman")], log)
        self.assertEqual(rows[0]["status"], "qualified")  # phone in the same row as the licensee's name
        self.assertTrue(db.q("SELECT 1 FROM phones WHERE e164='+18605552310' AND match_confidence='high'"))

    def test_discovery_and_source_config(self):
        from leadfinder import states
        states.DISCOVERY_API = self.base + "/catalog"
        res = states.discover("NY", "real estate license")
        self.assertEqual([r["dataset"] for r in res], ["ny01"])  # non-license dataset filtered out
        cfg = states.source_from_discovery(res[0], "Realtor / Real Estate Agent", "real estate")
        self.assertEqual((cfg["type"], cfg["state"], cfg["params"]["dataset"]), ("open_data", "NY", "ny01"))

    def test_column_detection(self):
        from leadfinder.sources.open_data import detect_columns
        c = detect_columns(["LicenseeName", "DBA Name", "Mailing City", "State", "Zip Code", "License Type", "License Status", "Business Phone"])
        self.assertEqual((c["raw_name"], c["business_name"], c["city"], c["zip"], c["license_type"], c["status"], c["phone"]),
                         ("LicenseeName", "DBA Name", "Mailing City", "Zip Code", "License Type", "License Status", "Business Phone"))

    def test_config_merge_keeps_user_edits(self):
        from leadfinder import config
        import json as j
        home = Path(tempfile.mkdtemp())
        old = [{"id": "fl_dbpr_re_rgn9", "name": "my renamed", "type": "fl_dbpr", "enabled": False, "params": {}}]
        (home / "sources.json").write_text(j.dumps(old))
        config.SOURCES_PATH = home / "sources.json"
        merged = config.load_sources_config()
        mine = next(s for s in merged if s["id"] == "fl_dbpr_re_rgn9")
        self.assertEqual((mine["name"], mine["enabled"], mine["state"]), ("my renamed", False, "FL"))
        self.assertTrue(any(s["id"] == "od_ny_realestate" for s in merged))


if __name__ == "__main__":
    unittest.main()
