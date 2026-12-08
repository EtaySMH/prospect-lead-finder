"""Updater against a fake GitHub API + download server."""
import functools, http.server, json, os, sys, tempfile, threading, unittest, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("LEADFINDER_HOME", tempfile.mkdtemp())

WEB = Path(tempfile.mkdtemp())


class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass


class Updater(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=str(WEB)))
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        os.environ["LEADFINDER_UPDATE_API"] = base
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
        with zipfile.ZipFile(WEB / "ProspectLeadFinder-source.zip", "w") as z:
            z.writestr("ProspectLeadFinder/main.py", "print('new')")
            z.writestr("ProspectLeadFinder/leadfinder/__init__.py", "__version__='9.9.9'")
        (WEB / "repos/me/plf/releases").mkdir(parents=True, exist_ok=True)
        (WEB / "repos/me/plf/releases/latest").write_text(json.dumps({
            "tag_name": "v9.9.9", "body": "Better matching",
            "assets": [{"name": "ProspectLeadFinder-source.zip", "browser_download_url": base + "/ProspectLeadFinder-source.zip"}]}))
        import importlib, leadfinder.updater as u
        cls.u = importlib.reload(u)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_finds_newer_and_stages(self):
        info = self.u.check("me/plf", current="1.1.0")
        self.assertEqual(info["version"], "9.9.9")
        root = self.u.download_and_stage(info)
        self.assertTrue((root / "main.py").exists())

    def test_no_update_when_current(self):
        self.assertIsNone(self.u.check("me/plf", current="9.9.9"))
        self.assertIsNone(self.u.check("", current="1.0.0"))

    def test_swap_script_keeps_data(self):
        root = self.u.download_and_stage(self.u.check("me/plf", current="1.0.0"))
        script = self.u.apply_and_restart(root)  # on Linux this only writes the script
        txt = script.read_text()
        self.assertIn("/XD data .venv", txt)
        self.assertIn("robocopy", txt)
        script.unlink()


if __name__ == "__main__":
    unittest.main()


class MobileCheck(unittest.TestCase):
    setUpClass = classmethod(lambda cls: Updater.setUpClass.__func__(cls))
    tearDownClass = classmethod(lambda cls: cls.srv.shutdown())

    def test_lookup_promotes_mobile_and_demotes_landline(self):
        import leadfinder.lookup as lk
        from leadfinder.db import Database
        from leadfinder.fetcher import Control
        d = WEB / "lookup"
        d.mkdir(exist_ok=True)
        (d / "+13055552301").write_text(json.dumps({"line_type_intelligence": {"type": "mobile"}}))
        (d / "+13055552302").write_text(json.dumps({"line_type_intelligence": {"type": "landline"}}))
        lk.URL = os.environ["LEADFINDER_UPDATE_API"] + "/lookup/{}?Fields=line_type_intelligence"
        db = Database(Path(tempfile.mkdtemp()) / "m.db")
        C = dict.fromkeys(("fetched", "new_records", "updated_records", "rejected", "duplicates", "phones_added", "invalid_phones"), 0)
        a = db.ingest({"raw_name": "Amy Stone", "source_id": "s", "phones": [{"raw": "305-555-2301", "match_confidence": "high"}]}, 1, C, set())
        b = db.ingest({"raw_name": "Ben Ford", "source_id": "s", "phones": [{"raw": "305-555-2302", "match_confidence": "high"}]}, 1, C, set())
        st = lambda pid: db.q("SELECT status FROM prospects WHERE id=?", (pid,))[0]["status"]
        db.require_mobile = True
        db.reclassify_all()
        self.assertEqual((st(a), st(b)), ("discovery", "discovery"))  # strict mode: unknown not yet confirmed
        n = lk.lookup_line_types(db, {"twilio_account_sid": "x", "twilio_auth_token": "y"}, Control(), lambda m: None)
        self.assertEqual(n, 2)
        self.assertEqual((st(a), st(b)), ("qualified", "discovery"))
