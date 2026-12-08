"""End-to-end tests: real HTTP against a local test website, real SQLite,
real CSV files. Run:  python -m unittest discover -s tests -v"""
import csv
import functools
import http.server
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT))
os.environ["LEADFINDER_HOME"] = tempfile.mkdtemp()
os.environ.setdefault("NO_PROXY", "127.0.0.1")
os.environ.setdefault("no_proxy", "127.0.0.1")

from leadfinder import exporter  # noqa: E402
from leadfinder.db import Database  # noqa: E402
from leadfinder.engine import run_sources  # noqa: E402
from leadfinder.fetcher import Control  # noqa: E402


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def read_csv(p):
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        handler = functools.partial(QuietHandler, directory=str(FIX / "site"))
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        # also serve the DBPR fixture over HTTP to exercise the download path
        shutil.copy(FIX / "dbpr_re_sample.csv", FIX / "site" / "RE_rgn_test.csv")
        cls.tmp = Path(tempfile.mkdtemp())
        cls.db = Database(cls.tmp / "t.db")
        cls.settings = {"user_agent": "LeadFinderTest/1.0", "min_delay_seconds": 0, "request_timeout": 10,
                        "max_pages_per_site": 20, "require_dnc_scrub_days": 31}
        cls.log = []
        srcs = [
            {"id": "dbpr", "name": "DBPR test", "type": "fl_dbpr",
             "params": {"urls": [cls.base + "/RE_rgn_test.csv"], "layout": "real_estate"}},
            {"id": "web", "name": "Roster test", "type": "website_roster",
             "params": {"start_urls": [cls.base + "/index.html"], "category": "Realtor / Real Estate Agent", "state": "FL"}},
            {"id": "prov", "name": "Provider test", "type": "csv_import",
             "params": {"path": str(FIX / "provider_sample.csv"), "provider_name": "TestProvider",
                        "is_provider": True, "phone_type_verified": True, "default_category": "Independent Professional"}},
        ]
        cls.totals = run_sources(cls.db, srcs, cls.settings, Control(), emit=cls.log.append)

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.db.close()
        (FIX / "site" / "RE_rgn_test.csv").unlink(missing_ok=True)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def person(self, first, last):
        r = self.db.q("SELECT * FROM prospects WHERE first_name=? AND last_name=?", (first, last))
        self.assertEqual(len(r), 1, f"expected exactly one {first} {last}, got {len(r)}")
        return r[0]

    def phones_of(self, pid):
        return {r["e164"]: dict(r) for r in self.db.q("SELECT * FROM phones WHERE prospect_id=?", (pid,))}

    # ---------------------------------------------------------------- tests
    def test_01_search_imports_records(self):
        n = self.db.q("SELECT COUNT(*) c FROM prospects")[0]["c"]
        # 5 people from DBPR + Kevin Ortiz from site + Derek, Priya, Sam from provider
        self.assertEqual(n, 9, "\n".join(map(str, self.log)))

    def test_02_dbpr_dedup_and_business_rejected(self):
        self.person("Maria", "Gonzalez")
        rej = [r["reason"] for r in self.db.q("SELECT reason FROM rejected")]
        self.assertIn("duplicate within batch", rej)
        self.assertTrue(any(r.startswith("incomplete") for r in rej))  # SUNSHINE HOLDINGS LLC + blank first name

    def test_03_names_and_phones_matched(self):
        maria = self.person("Maria", "Gonzalez")
        ph = self.phones_of(maria["id"])
        self.assertIn("+13055552345", ph)
        self.assertEqual(ph["+13055552345"]["phone_type"], "mobile")  # labeled "Cell:" on the page
        self.assertEqual(maria["status"], "qualified")
        self.assertEqual(maria["license_number"], "SL3300001")
        self.assertFalse(self.db.q("SELECT 1 FROM prospects WHERE last_name='Campo'"))  # inactive skipped  # merged onto the DBPR record
        raj = self.person("Raj", "Patel")
        self.assertIn("+18135552400", self.phones_of(raj["id"]))  # JSON-LD
        self.assertEqual(raj["status"], "qualified")  # unknown line type is fine by default (OnlySales checks it)
        self.db.require_mobile = True
        self.db.reclassify(raj["id"])
        self.assertEqual(self.person("Raj", "Patel")["status"], "discovery")  # strict setting
        self.db.require_mobile = False
        self.db.reclassify(raj["id"]); self.db.commit()

    def test_04_shared_office_number_not_used(self):
        kevin = self.person("Kevin", "Ortiz")
        ph = self.phones_of(kevin["id"])
        self.assertEqual(ph["+13055552000"]["shared"], 1)
        self.assertEqual(kevin["status"], "discovery")
        maria = self.person("Maria", "Gonzalez")
        self.assertEqual(self.phones_of(maria["id"])["+13055552000"]["shared"], 1)

    def test_05_fax_skipped_robots_respected(self):
        all_nums = {r["e164"] for r in self.db.q("SELECT e164 FROM phones")}
        self.assertNotIn("+13055552001", all_nums)        # fax
        self.assertNotIn("+13055552777", all_nums)        # robots.txt-disallowed page
        self.assertFalse(self.db.q("SELECT 1 FROM prospects WHERE last_name='Person'"))
        unmatched = self.db.q("SELECT phone_raw FROM rejected WHERE reason LIKE 'unmatched: phone published%'")
        self.assertTrue(any("2999" in r["phone_raw"] for r in unmatched))  # front-desk line, no person

    def test_06_missing_and_malformed_phones(self):
        self.assertEqual(self.person("Priya", "Shah")["status"], "discovery")
        sam = self.person("Sam", "Lee")
        self.assertEqual(sam["status"], "discovery")
        self.assertTrue(self.db.q("SELECT 1 FROM rejected WHERE reason LIKE 'malformed phone%' AND phone_raw='555-12'"))
        self.assertEqual(self.person("Carlos", "Del Rio")["status"], "discovery")

    def test_07_cross_source_merge(self):
        linda = self.person("Linda", "Nguyen")
        srcs = {r["source_id"] for r in self.db.q("SELECT source_id FROM provenance WHERE prospect_id=?", (linda["id"],))}
        self.assertEqual(srcs, {"dbpr", "web", "prov"})
        ph = self.phones_of(linda["id"])["+13055552346"]
        self.assertEqual(ph["verification_status"], "provider-supplied")  # upgraded from publicly-listed
        self.assertEqual(ph["phone_type"], "mobile")

    def test_08_text_ready_requires_consent_and_dnc(self):
        linda = self.person("Linda", "Nguyen")
        self.assertEqual(linda["text_ready"], 0)  # consent on file but no DNC list imported yet
        self.assertIn("no Do-Not-Call list imported", linda["status_note"])
        nums = (FIX / "dnc_sample.txt").read_text().split()
        self.db.import_suppression("federal_dnc", nums, "dnc_sample.txt")
        linda = self.person("Linda", "Nguyen")
        self.assertEqual(linda["text_ready"], 1)
        derek = self.person("Derek", "Holt")
        self.assertEqual(derek["status"], "discovery")  # his number is on the DNC list
        self.assertIn("suppression", derek["status_note"])
        maria = self.person("Maria", "Gonzalez")
        self.assertEqual(maria["text_ready"], 0)  # no consent

    def test_09_exports(self):
        out = self.tmp / "out"
        nq = exporter.export_qualified(self.db, out / "q.csv")
        rows = read_csv(out / "q.csv")
        self.assertEqual(nq, len(rows))
        self.assertEqual(list(rows[0].keys()), exporter.QUALIFIED_COLUMNS)
        for r in rows:
            self.assertTrue(r["First Name"] and r["Last Name"] and len(r["Phone"]) == 10 and r["Phone"].isdigit())
        self.assertEqual(len({r["Phone"] for r in rows}), len(rows))  # no duplicate phones
        names_q = {(r["First Name"], r["Last Name"]) for r in rows}
        self.assertIn(("Maria", "Gonzalez"), names_q)
        self.assertNotIn(("Kevin", "Ortiz"), names_q)
        self.assertNotIn(("Priya", "Shah"), names_q)
        self.assertTrue(all(r["Phone Type"] not in ("landline", "business") for r in rows))
        exporter.export_qualified(self.db, out / "t.csv", text_ready_only=True)
        tr = read_csv(out / "t.csv")
        self.assertTrue(all(r["Contact Permission Status"] == "documented consent" for r in tr))
        exporter.export_discovery(self.db, out / "d.csv")
        self.assertTrue(any(r["Last Name"] == "Shah" for r in read_csv(out / "d.csv")))
        exporter.export_rejected(self.db, out / "r.csv")
        self.assertTrue(len(read_csv(out / "r.csv")) >= 4)
        raw = (out / "q.csv").read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw)  # Excel-friendly

    def test_10_rerun_is_idempotent(self):
        before = self.db.q("SELECT COUNT(*) c FROM prospects")[0]["c"]
        srcs = [{"id": "prov", "name": "Provider again", "type": "csv_import",
                 "params": {"path": str(FIX / "provider_sample.csv"), "is_provider": True}}]
        run_sources(self.db, srcs, self.settings, Control(), emit=lambda m: None)
        self.assertEqual(self.db.q("SELECT COUNT(*) c FROM prospects")[0]["c"], before)

    def test_11_opt_out_removes_from_exports(self):
        linda = self.person("Linda", "Nguyen")
        self.db.revoke_consent("+13055552346", "replied STOP")
        self.db.commit()
        linda = self.person("Linda", "Nguyen")
        self.assertEqual(linda["text_ready"], 0)
        self.assertEqual(linda["status"], "discovery")

    def test_12b_carrier_check_makes_unknown_qualify(self):
        raj = self.person("Raj", "Patel")
        self.db.require_mobile = True
        self.db.reclassify(raj["id"])
        self.assertEqual(self.person("Raj", "Patel")["status"], "discovery")
        self.db.x("UPDATE phones SET phone_type='mobile', type_basis='carrier lookup', verification_status='verified' WHERE prospect_id=?", (raj["id"],))
        self.db.reclassify(raj["id"]); self.db.commit()
        self.assertEqual(self.person("Raj", "Patel")["status"], "qualified")
        # strict mode: a 'Cell:' label alone is no longer enough
        self.db.require_carrier_mobile = True
        self.db.reclassify_all()
        self.assertEqual(self.person("Maria", "Gonzalez")["status"], "discovery")
        self.assertEqual(self.person("Raj", "Patel")["status"], "qualified")
        self.db.require_carrier_mobile = False
        self.db.require_mobile = False
        self.db.reclassify_all()

    def test_12_score_explained(self):
        maria = self.person("Maria", "Gonzalez")
        self.assertGreater(maria["score"], 0)
        self.assertIn("Complete full name", maria["score_reasons"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
