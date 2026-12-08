"""Import a CSV you are authorized to use: an export from a licensed data
provider, your own opt-in form/landing-page leads, a purchased list with
documented permissions, or a spreadsheet you built. Columns are matched
by header name automatically (see ALIASES)."""
import csv
import re
from pathlib import Path

from .base import Source

ALIASES = {
    "first_name": ["first name", "first", "firstname", "fname", "given name"],
    "last_name": ["last name", "last", "lastname", "lname", "surname", "family name"],
    "raw_name": ["full name", "name", "contact name", "licensee name"],
    "phone": ["phone", "phone number", "mobile", "cell", "mobile phone", "cell phone", "telephone", "phone 1", "primary phone"],
    "phone_type": ["phone type", "line type"],
    "address": ["address", "street", "street address", "address 1", "address1", "mailing address"],
    "city": ["city", "town"], "state": ["state", "st", "province"], "zip": ["zip", "zip code", "zipcode", "postal code", "postal"],
    "county": ["county"], "occupation": ["occupation", "job title", "title", "profession"],
    "business_name": ["business name", "company", "company name", "business"],
    "brokerage": ["brokerage", "employer", "brokerage or employer"],
    "website": ["website", "web site", "url", "business website"],
    "category": ["prospect category", "category"],
    "source_url": ["source url", "source"],
    "license_number": ["license number", "license #", "license"],
    "dob": ["dob", "date of birth", "birthdate"],
    "income": ["income", "household income"],
    "consent_date": ["consent date", "opt-in date", "optin date", "consent obtained"],
    "consent_method": ["consent method", "opt-in method", "optin method"],
    "consent_evidence": ["consent evidence", "opt-in evidence", "consent proof", "opt-in url", "consent record"],
}
TYPE_MAP = {"mobile": "mobile", "cell": "mobile", "wireless": "mobile", "landline": "landline",
            "fixed": "landline", "business": "business", "voip": "unknown"}


def _norm(h):
    return re.sub(r"[^a-z0-9#]+", " ", (h or "").lower()).strip()


class CSVImport(Source):
    type = "csv_import"
    label = "CSV import (authorized data)"
    quality = "user"
    description = "Import an authorized CSV (provider export, your opt-in leads, your own list)."
    param_help = {
        "path": "CSV file path",
        "provider_name": "Who supplied this data (kept as provenance)",
        "is_provider": "true if from a licensed data provider (phones marked provider-supplied)",
        "phone_type_verified": "true if the provider's phone-type column is a carrier lookup",
        "default_state": "State to use when the file has none",
        "default_category": "Category to use when the file has none",
    }

    def __init__(self, cfg):
        super().__init__(cfg)
        if self.params.get("is_provider"):
            self.quality = "provider"

    def run(self, ctx):
        if self.params.get("url"):  # e.g. another state's public license CSV
            import hashlib
            path = Path(ctx.cache_dir) / ("csv_" + hashlib.md5(self.params["url"].encode()).hexdigest()[:10] + ".csv")
            ctx.log(f"Downloading {self.params['url']}")
            ctx.fetcher.download(self.params["url"], path, api=True)
        else:
            path = Path(self.params["path"])
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
        reader = csv.DictReader(text.splitlines())
        colmap = {}
        for h in reader.fieldnames or []:
            n = _norm(h)
            for field, al in ALIASES.items():
                if n in al and field not in colmap:
                    colmap[field] = h
        ctx.log(f"Column mapping: {colmap}")
        if "phone" not in colmap:
            ctx.log("No phone column found — all rows will go to Discovery")
        provider = self.params.get("provider_name") or path.name
        is_provider = bool(self.params.get("is_provider"))
        for row in reader:
            if ctx.stopped():
                return
            g = lambda f: (row.get(colmap[f]) or "").strip() if f in colmap else ""
            rec = {f: g(f) or None for f in ("first_name", "last_name", "raw_name", "address", "city", "state", "zip", "county",
                                              "occupation", "business_name", "brokerage", "website", "category",
                                              "license_number")}
            rec["state"] = rec["state"] or self.params.get("default_state")
            rec["category"] = rec["category"] or self.params.get("default_category")
            rec["source_url"] = g("source_url") or f"file:{path.name}"
            if is_provider:
                if g("dob"):
                    rec["dob"], rec["dob_source"] = g("dob"), provider
                if g("income"):
                    rec["income"], rec["income_source"] = g("income"), provider
            if g("phone"):
                ptype = TYPE_MAP.get(g("phone_type").lower(), "unknown")
                verified_type = is_provider and self.params.get("phone_type_verified") and ptype != "unknown"
                rec["phones"] = [{
                    "raw": g("phone"), "type": ptype,
                    "type_basis": "provider carrier lookup" if verified_type else ("column in import file" if ptype != "unknown" else None),
                    "status": "provider-supplied" if is_provider else "unverified",
                    "match_confidence": "high",  # the row itself ties name and phone together
                }]
            if g("consent_date") and g("consent_method") and g("consent_evidence"):
                rec["consent"] = {"obtained_at": g("consent_date"), "method": g("consent_method"),
                                  "evidence": g("consent_evidence"), "recorded_by": f"import:{provider}"}
            ctx.counters["fetched"] += 1
            yield rec
