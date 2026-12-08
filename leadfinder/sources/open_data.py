"""Any state's open-data license file.

Works with:
  * Socrata portals (data.ny.gov, data.ct.gov, data.colorado.gov, data.texas.gov,
    data.wa.gov, ...): give `domain` + `dataset` id; rows are paged through the
    official SODA API, optionally narrowed with a full-text query `q`.
  * Any direct CSV download URL (CKAN portals, agency "download" pages): give `url`.

Column names differ by state, so columns are recognized by name automatically
(first/last/full name, business, city, state, ZIP, phone, license number/type,
status). You can override any column with `columns`: {"first_name": "FirstName"}.
"""
import csv
import hashlib
import io
import re
from pathlib import Path
from urllib.parse import quote

from .. import names
from .base import Source

# Ordered patterns: the first header that matches wins for each field.
COLUMN_PATTERNS = {
    "first_name": [r"^first[\s_]*name$", r"^first$", r"^fname$", r"first[\s_]*name", r"given"],
    "last_name": [r"^last[\s_]*name$", r"^last$", r"^lname$", r"last[\s_]*name", r"surname", r"family[\s_]*name"],
    "middle_name": [r"middle"],
    "raw_name": [r"^(licensee|license[\s_]*holder|holder|individual|person|full|owner|agent|practitioner|credential[\s_]*holder)?[\s_]*name$",
                 r"licensee[\s_]*name", r"holder[\s_]*name", r"^name"],
    "business_name": [r"business[\s_]*name", r"^dba", r"doing[\s_]*business", r"company", r"firm[\s_]*name", r"employer",
                      r"broker[\s_]*name", r"associated[\s_]*broker", r"business"],
    "address": [r"^(business|mailing|physical|practice)?[\s_]*(street|address)[\s_]*(1|line[\s_]*1)?$", r"address[\s_]*1", r"street", r"address"],
    "city": [r"^(business|mailing|physical|practice)?[\s_]*city$", r"city"],
    "state": [r"^(business|mailing|physical|practice)?[\s_]*state$", r"^st$", r"state"],
    "zip": [r"zip", r"postal"],
    "county": [r"county"],
    "phone": [r"phone", r"telephone", r"^tel"],
    "license_number": [r"license[\s_]*(number|no|#|num)", r"credential[\s_]*(number|no|#)", r"^lic[\s_]*(no|num|#)", r"license$"],
    "license_type": [r"license[\s_]*type", r"credential[\s_]*type", r"^credential$", r"^license[\s_]*description$", r"profession", r"occupation", r"license[\s_]*class",
                     r"type[\s_]*description", r"^description$", r"^type$", r"category"],
    "status": [r"^(license|credential)?[\s_]*status$", r"status"],
    "email": [r"e[\s\-_]*mail"],
}
BUSINESS_TYPE = re.compile(r"\b(office|corporation|corp|company|branch|partnership|llc|firm|school|entity|facility|business)\b", re.I)


def detect_columns(headers, overrides=None):
    """Map our field names to the file's header names."""
    norm = {h: re.sub(r"[^a-z0-9#]+", " ", (h or "").lower()).strip() for h in headers}
    used, out = set(), {}
    for field, pats in COLUMN_PATTERNS.items():
        for pat in pats:
            hit = next((h for h in headers if h not in used and re.search(pat, norm[h])), None)
            if hit:
                if field == "raw_name" and re.search(r"business|dba|company|firm|broker|employer|school|entity", norm[hit]):
                    continue
                out[field] = hit
                used.add(hit)
                break
    for k, v in (overrides or {}).items():
        if v in headers:
            out[k] = v
    if "first_name" in out and "last_name" in out:
        out.pop("raw_name", None)  # separate columns are more reliable than a combined one
    return out


def flip_last_first(name: str) -> str:
    """'TSANG ALBERT J' -> 'ALBERT J TSANG' (for files that list last name first without a comma)."""
    toks = name.split()
    return " ".join(toks[1:] + toks[:1]) if len(toks) >= 2 else name


class OpenData(Source):
    type = "open_data"
    label = "State open-data license file (any state)"
    quality = "government"
    description = "Any state's open-data portal dataset (Socrata domain + dataset id) or any CSV download URL."
    param_help = {
        "state": "Two-letter state this data covers (used by the state toggles)",
        "domain": "Socrata portal domain, e.g. data.ny.gov (leave empty if using url)",
        "dataset": "Socrata dataset id, e.g. yg7h-zjbf",
        "q": "Optional full-text filter sent to the portal, e.g. real estate",
        "url": "Direct CSV download URL (instead of domain + dataset)",
        "keywords": "Optional list: keep rows where license type/any column contains one of these",
        "keep_status": "Optional list: keep rows whose status contains one of these (e.g. ['active','current'])",
        "name_order": "auto | last_first (files listing 'LAST FIRST' with no comma)",
        "category": "Prospect category to assign (e.g. Realtor / Real Estate Agent)",
        "columns": "Optional {field: header} overrides if auto-detection picks the wrong column",
        "page_size": "Rows per API page (default 50000)",
        "max_records": "Optional cap per run (0 = no cap)",
    }

    # ------------------------------------------------------------ fetching
    def _socrata_pages(self, ctx):
        dom, ds = self.params["domain"].strip().strip("/"), self.params["dataset"].strip()
        base = dom if re.match(r"^https?://", dom) else f"https://{dom}"
        size = int(self.params.get("page_size") or 50000)
        q = self.params.get("q")
        offset = 0
        while True:
            if ctx.stopped():
                return
            url = f"{base}/resource/{ds}.csv?$limit={size}&$offset={offset}&$order=:id"
            if q:
                url += "&$q=" + quote(q)
            ctx.log(f"Fetching rows {offset:,}–{offset + size:,} from {dom}/{ds}")
            r = ctx.fetcher.get(url, api=True)
            text = r.content.decode("utf-8-sig", errors="replace")
            rows = list(csv.DictReader(io.StringIO(text)))
            yield rows, f"{base}/d/{ds}"
            if len(rows) < size:
                return
            offset += size

    def _csv_file(self, ctx):
        url = self.params["url"]
        dest = Path(ctx.cache_dir) / ("od_" + hashlib.md5(url.encode()).hexdigest()[:10] + ".csv")
        ctx.log(f"Downloading {url}")
        last = [0]

        def prog(got, total):
            if got - last[0] > 5_000_000:
                last[0] = got
                ctx.log(f"  ...{got/1e6:.0f} MB" + (f" of {total/1e6:.0f} MB" if total else ""))
        ctx.fetcher.download(url, dest, prog, api=True)
        with open(dest, encoding="utf-8-sig", errors="replace", newline="") as f:
            batch = []
            for row in csv.DictReader(f):
                batch.append(row)
                if len(batch) >= 5000:
                    yield batch, url
                    batch = []
            if batch:
                yield batch, url

    # ------------------------------------------------------------- running
    def run(self, ctx):
        pages = self._socrata_pages(ctx) if self.params.get("domain") and self.params.get("dataset") else self._csv_file(ctx)
        kw = [k.lower() for k in self.params.get("keywords", []) if k]
        keep_status = [s.lower() for s in self.params.get("keep_status", []) if s]
        cap = int(self.params.get("max_records") or 0)
        cols, n, skipped = None, 0, {"business": 0, "filtered": 0}
        for rows, src_url in pages:
            for row in rows:
                if ctx.stopped():
                    return
                if cols is None:
                    cols = detect_columns(list(row.keys()), self.params.get("columns"))
                    ctx.log(f"Columns recognized: {cols}")
                    if not ({"first_name", "last_name"} <= cols.keys() or "raw_name" in cols):
                        ctx.log("Couldn't find a person-name column in this dataset. Set 'columns' in the source settings.")
                        return
                g = lambda f: (row.get(cols[f]) or "").strip() if f in cols else ""
                ltype = g("license_type")
                if kw and not any(k in (ltype.lower() if ltype else " ".join(row.values()).lower()) for k in kw):
                    skipped["filtered"] += 1
                    continue
                if keep_status and "status" in cols and not any(re.search(rf"\b{re.escape(s)}\b", g("status").lower()) for s in keep_status):
                    skipped["filtered"] += 1
                    continue
                if ltype and BUSINESS_TYPE.search(ltype) and not re.search(r"agent|salesperson|broker\b|individual", ltype, re.I):
                    skipped["business"] += 1
                    continue
                rec = self._to_record(g, ltype, src_url)
                if rec is None:
                    skipped["business"] += 1
                    continue
                ctx.counters["fetched"] += 1
                yield rec
                n += 1
                if cap and n >= cap:
                    break
            if cap and n >= cap:
                break
        ctx.log(f"Skipped {skipped['business']:,} business/organization rows and {skipped['filtered']:,} rows outside your filters")

    def _to_record(self, g, ltype, src_url):
        first, last, raw = g("first_name"), g("last_name"), g("raw_name")
        if raw and not (first and last):
            if self.params.get("name_order") == "last_first" and "," not in raw:
                raw = flip_last_first(raw)
            if not names.split_name(raw):
                return None
        rec = {
            "first_name": first or None, "last_name": last or None, "raw_name": raw or None,
            "middle_name": g("middle_name") or None,
            "address": g("address").title() or None, "city": g("city").title() or None,
            "state": (g("state") or self.params.get("state") or "")[:2].upper() or None,
            "zip": g("zip") or None, "county": g("county").title() or None,
            "license_number": g("license_number") or None, "license_status": g("status") or None,
            "occupation": ltype.title() if ltype else self.params.get("occupation"),
            "category": self.params.get("category") or _category_for(ltype),
            "source_url": src_url,
        }
        biz = g("business_name")
        if biz:
            rec["brokerage" if re.search(r"real estate|realt|broker|sales", ltype or "", re.I) else "business_name"] = biz.title()
        ph = g("phone")
        if ph:
            # A phone in the same row as the person's name, published by the licensing agency
            rec["phones"] = [{"raw": ph, "status": "publicly-listed", "match_confidence": "high"}]
        return rec


def _category_for(ltype: str) -> str:
    t = (ltype or "").lower()
    if "broker" in t and "real" in t:
        return "Real Estate Broker"
    if "real estate" in t or "salesperson" in t or "sales agent" in t or "realt" in t:
        return "Realtor / Real Estate Agent"
    if "contractor" in t:
        return "Small Business Owner"
    return "Independent Professional"
