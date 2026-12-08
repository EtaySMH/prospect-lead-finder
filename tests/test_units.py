import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("LEADFINDER_HOME", tempfile.mkdtemp())

from leadfinder import names, phones  # noqa: E402
from leadfinder.db import Database  # noqa: E402

C = lambda: dict.fromkeys(("fetched", "new_records", "updated_records", "rejected", "duplicates", "phones_added", "invalid_phones"), 0)


class Units(unittest.TestCase):
    def test_phone_parse(self):
        self.assertEqual(phones.parse("(305) 555-2345").e164, "+13055552345")
        self.assertEqual(phones.parse("+1 305.555.2345 ext 9").e164, "+13055552345")
        for bad in ("555-12", "(000) 123-4567", "305-555-0150", "1111111111"):
            self.assertFalse(phones.parse(bad).valid, bad)
        self.assertTrue(phones.parse("800-555-2000").toll_free)
        self.assertEqual(phones.format_for_export("+13055552345", "pretty"), "(305) 555-2345")

    def test_labels(self):
        self.assertEqual(phones.label_type("Cell: "), "mobile")
        self.assertEqual(phones.label_type("Office: "), "business")
        self.assertEqual(phones.label_type("Fax: "), "fax")
        self.assertEqual(phones.label_type("Phone: "), "unknown")  # a generic label is not evidence of mobile

    def test_names(self):
        self.assertEqual(names.split_name("SMITH, JOHN A JR"), ("John", "A", "Smith"))
        self.assertEqual(names.split_name("Carlos del Rio"), ("Carlos", "", "Del Rio"))
        self.assertEqual(names.split_name("MCDONALD, SEAN"), ("Sean", "", "McDonald"))
        for not_person in ("Coastal Realty Group LLC", "Contact Us", "Our Agents", "Smith Properties", "J Smith"):
            self.assertIsNone(names.split_name(not_person), not_person)

    def test_ambiguous_same_name_not_merged(self):
        db = Database(Path(tempfile.mkdtemp()) / "a.db")
        seen = set()
        for lic in ("SL1", "SL2"):
            db.ingest({"raw_name": "LEE, ANNA", "zip": "33101", "state": "FL", "license_number": lic, "source_id": "s"}, 1, C(), seen)
        self.assertEqual(db.q("SELECT COUNT(*) c FROM prospects")[0]["c"], 2)
        # a website listing for "Anna Lee" in that ZIP must not be glued onto either one
        db.ingest({"raw_name": "Anna Lee", "zip": "33101", "state": "FL", "source_id": "w",
                   "phones": [{"raw": "305-555-2222", "match_confidence": "high"}]}, 2, C(), set())
        withphone = db.q("SELECT p.license_number FROM prospects p JOIN phones f ON f.prospect_id=p.id")
        self.assertEqual([r["license_number"] for r in withphone], [None])

    def test_never_invents_phone(self):
        db = Database(Path(tempfile.mkdtemp()) / "b.db")
        pid = db.ingest({"raw_name": "DOE, JANE", "source_id": "s"}, 1, C(), set())
        self.assertEqual(db.q("SELECT COUNT(*) c FROM phones")[0]["c"], 0)
        self.assertEqual(db.q("SELECT status FROM prospects WHERE id=?", (pid,))[0]["status"], "discovery")

    def test_consent_requires_evidence(self):
        db = Database(Path(tempfile.mkdtemp()) / "c.db")
        with self.assertRaises(ValueError):
            db.add_consent("+13055552345", "2026-01-01", "web form", "")


if __name__ == "__main__":
    unittest.main()
