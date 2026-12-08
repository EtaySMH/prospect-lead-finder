"""Florida DBPR public licensee download files (free, weekly, Chapter 119 F.S.).

These files give name, mailing address, county, license number/status and,
for real estate, the employing brokerage. They do NOT include phone numbers,
so records from here land in the Discovery list until a phone is matched
from another source (business website roster or an authorized provider)."""
import csv
import hashlib
import io
from pathlib import Path

from .base import Source

LAYOUTS = {
    # Actual column order of the DBPR real-estate extracts (RE_rgn*.csv), verified
    # against the live Broward file on 2026-12-08. 23 columns, no header row.
    "real_estate": ["board", "occupation", "name", "dba", "rank", "addr1", "addr2", "addr3", "city", "state", "zip",
                    "county_code", "county", "license_number", "primary_status", "secondary_status", "orig_date",
                    "eff_date", "exp_date", "alt_license", "self_proprietor", "employer", "employer_license"],
    # Standard DBPR layout used by most other boards (e.g. home inspectors)
    "standard": ["board", "occupation", "name", "dba", "class_code", "addr1", "addr2", "addr3", "city",
                 "state", "zip", "county", "license_number", "primary_status", "secondary_status", "orig_date",
                 "eff_date", "exp_date", "blank", "renewal_period", "alt_license"],
}
# Occupation codes in the real-estate files that are individual people.
# 2502 = corporation, 2504 = branch office, etc. are businesses, not prospects.
RE_PERSON_CODES = ("2501",)

RE_RANKS = {
    "BK": ("Real Estate Broker", "Real Estate Broker"),
    "BL": ("Realtor / Real Estate Agent", "Real Estate Broker-Sales Associate"),
    "SL": ("Realtor / Real Estate Agent", "Real Estate Sales Associate"),
}


def _biz(s):
    """Title-case a business name but keep LLC/INC/PA etc. uppercase."""
    keep = {"LLC", "INC", "PA", "PLLC", "LLP", "LP", "PC", "USA", "FL", "II", "III"}
    return " ".join(w if w.upper().strip(".,") in keep else w.capitalize() for w in (s or "").upper().split()) or None


class FloridaDBPR(Source):
    type = "fl_dbpr"
    label = "Florida DBPR licensee file"
    quality = "government"
    description = "Free weekly licensee CSVs from myfloridalicense.com (no phone numbers in these files)."
    param_help = {
        "urls": "List of DBPR download URLs (or leave empty and set local_file)",
        "local_file": "Path to a DBPR CSV you already downloaded",
        "layout": "real_estate | standard",
        "category": "Prospect category for non-real-estate files",
        "occupation": "Occupation label for non-real-estate files",
        "counties": "Optional list of county names/codes to keep",
        "cities": "Optional list of cities to keep",
        "zips": "Optional list of ZIP prefixes to keep",
        "keep_secondary_status": "Default ['Active']. Use [] to also keep inactive licensees",
        "max_records": "Optional cap per run (0 = no cap)",
    }

    def _files(self, ctx):
        if self.params.get("local_file"):
            yield Path(self.params["local_file"]), "file:///" + str(Path(self.params["local_file"])).replace("\\", "/")
        for url in self.params.get("urls", []):
            if ctx.stopped():
                return
            dest = Path(ctx.cache_dir) / ("dbpr_" + hashlib.md5(url.encode()).hexdigest()[:10] + ".csv")
            ctx.log(f"Downloading {url}")
            last = [0]

            def prog(got, total):
                if got - last[0] > 2_000_000:
                    last[0] = got
                    ctx.log(f"  ...{got/1e6:.1f} MB" + (f" of {total/1e6:.1f} MB" if total else ""))
            ctx.fetcher.download(url, dest, prog, api=True)  # published bulk download
            yield dest, url

    def run(self, ctx):
        layout = LAYOUTS[self.params.get("layout", "real_estate")]
        counties = {c.strip().upper() for c in self.params.get("counties", []) if c.strip()}
        cities = {c.strip().upper() for c in self.params.get("cities", []) if c.strip()}
        zips = [z.strip() for z in self.params.get("zips", []) if z.strip()]
        keep_sec = {s.upper() for s in self.params.get("keep_secondary_status", ["Active"])}
        is_re = self.params.get("layout", "real_estate") == "real_estate"
        skipped = {"business": 0, "status": 0, "area": 0}
        cap = int(self.params.get("max_records") or 0)
        n = 0
        for path, url in self._files(ctx):
            raw = path.read_bytes()
            text = raw.decode("utf-8-sig", errors="replace") if raw[:3] == b"\xef\xbb\xbf" else raw.decode("latin-1")
            reader = csv.reader(io.StringIO(text))
            for i, row in enumerate(reader):
                if ctx.stopped():
                    return
                if not row or (i == 0 and any("name" in c.lower() for c in row[:4])):
                    continue  # header row
                d = {k: (row[j].strip() if j < len(row) else "") for j, k in enumerate(layout)}
                if is_re and not d["occupation"].startswith(RE_PERSON_CODES):
                    skipped["business"] += 1
                    continue
                if (counties and d["county"].upper() not in counties and d.get("county_code", "").upper() not in counties) \
                        or (cities and d["city"].upper() not in cities) or (zips and not any(d["zip"].startswith(z) for z in zips)):
                    skipped["area"] += 1
                    continue
                if keep_sec and d["secondary_status"].upper() not in keep_sec:
                    skipped["status"] += 1
                    continue
                ctx.counters["fetched"] += 1
                yield self._to_record(d, url)
                n += 1
                if cap and n >= cap:
                    break
            ctx.log(f"Skipped {skipped['business']:,} brokerage/branch-office (business) rows, "
                    f"{skipped['status']:,} inactive licensees, {skipped['area']:,} outside your search area")
            if cap and n >= cap:
                return

    def _to_record(self, d, url):
        rec = {
            "raw_name": d["name"],
            "address": " ".join(" ".join(x.split()) for x in (d["addr1"], d["addr2"], d["addr3"]) if x).title() or None,
            "city": d["city"].title(), "state": d["state"], "zip": d["zip"],
            "county": d["county"].title(), "license_number": d["license_number"],
            "license_status": "/".join(x for x in (d["primary_status"], d["secondary_status"]) if x),
            "business_name": _biz(d.get("dba", "")), "source_url": url,
        }
        if "rank" in d:  # real estate layout
            rank = (d["rank"] or "").upper()[:2]  # e.g. "SL Sales Associate" -> SL
            cat, occ = RE_RANKS.get(rank, ("Realtor / Real Estate Agent", f"Real Estate Licensee ({d['rank']})"))
            if d.get("alt_license"):
                rec["license_number"] = d["alt_license"]  # e.g. SL3624789
            rec["category"], rec["occupation"] = cat, occ
            rec["brokerage"] = _biz(d.get("employer", ""))
            if d.get("self_proprietor"):
                rec["self_employed"] = 1
        else:
            rec["category"] = self.params.get("category") or "Independent Professional"
            rec["occupation"] = self.params.get("occupation") or d.get("occupation")
        return rec
