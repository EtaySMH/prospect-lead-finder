"""US states, their open-data portals, and discovery of license datasets."""
import os
import re

import requests

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}

# State open-data portals on the Socrata platform (searchable through the Socrata Discovery API).
SOCRATA_DOMAINS = {
    "NY": ["data.ny.gov"], "CT": ["data.ct.gov"], "CO": ["data.colorado.gov"], "TX": ["data.texas.gov"],
    "WA": ["data.wa.gov"], "MD": ["opendata.maryland.gov"], "DE": ["data.delaware.gov"], "OR": ["data.oregon.gov"],
    "VT": ["data.vermont.gov"], "NJ": ["data.nj.gov"], "MO": ["data.mo.gov"], "IA": ["data.iowa.gov"],
    "UT": ["opendata.utah.gov"], "MI": ["data.michigan.gov"], "PA": ["data.pa.gov"], "HI": ["data.hawaii.gov"],
    "NE": ["data.nebraska.gov"], "OK": ["data.ok.gov"], "IL": ["data.illinois.gov"],
}
# CKAN-based state portals (searchable through the CKAN package_search API).
CKAN_DOMAINS = {"CA": ["data.ca.gov"], "IL": ["data.illinois.gov"], "VA": ["data.virginia.gov"], "MA": ["data.mass.gov"]}

DISCOVERY_API = os.environ.get("LEADFINDER_DISCOVERY_API", "https://api.us.socrata.com/api/catalog/v1")
LICENSE_WORDS = re.compile(r"licen[cs]e|credential|registrant|roster|salesperson|broker|agent|contractor|professional", re.I)


def discover(state: str, query: str = "real estate license", timeout=20, http=requests):
    """Search the state's open-data portal(s) for license datasets.
    Returns [{state, title, description, domain, dataset, url, kind, rows}] (best first)."""
    out = []
    for dom in SOCRATA_DOMAINS.get(state, []):
        r = http.get(DISCOVERY_API, params={"domains": dom, "search_context": dom, "q": query, "only": "dataset", "limit": 40},
                     timeout=timeout, headers={"User-Agent": "ProspectLeadFinder"})
        r.raise_for_status()
        for res in r.json().get("results", []):
            rs = res.get("resource", {})
            title, desc = rs.get("name", ""), (rs.get("description") or "")[:300]
            if not LICENSE_WORDS.search(title + " " + desc):
                continue
            out.append({"state": state, "title": title, "description": desc, "domain": dom, "dataset": rs.get("id"),
                        "url": res.get("permalink") or res.get("link"), "kind": "socrata",
                        "rows": rs.get("page_views", {}).get("page_views_total")})
    for dom in CKAN_DOMAINS.get(state, []):
        try:
            r = http.get(f"https://{dom}/api/3/action/package_search", params={"q": query, "rows": 30}, timeout=timeout,
                         headers={"User-Agent": "ProspectLeadFinder"})
            r.raise_for_status()
        except Exception:
            continue
        for pkg in r.json().get("result", {}).get("results", []):
            title, desc = pkg.get("title", ""), (pkg.get("notes") or "")[:300]
            if not LICENSE_WORDS.search(title + " " + desc):
                continue
            for res in pkg.get("resources", []):
                fmt = (res.get("format") or "").lower()
                if fmt == "csv" or (res.get("url") or "").lower().endswith(".csv") or "datastore/dump" in (res.get("url") or ""):
                    out.append({"state": state, "title": f"{title} — {res.get('name') or 'CSV'}", "description": desc,
                                "domain": dom, "dataset": None, "url": res.get("url"), "kind": "csv", "rows": None})
                    break
    return out


def source_from_discovery(item: dict, category: str = "", q: str = "") -> dict:
    """Turn a discovery result into a source config entry."""
    sid = re.sub(r"[^a-z0-9]+", "_", f"od_{item['state']}_{item.get('dataset') or item['title']}".lower())[:60]
    params = {"state": item["state"], "keep_status": ["active", "current"], "name_order": "auto", "category": category}
    if item["kind"] == "socrata":
        params.update({"domain": item["domain"], "dataset": item["dataset"], "q": q})
    else:
        params.update({"url": item["url"], "keywords": [q] if q else []})
    return {"id": sid, "name": f"{item['state']} – {item['title']}"[:120], "type": "open_data", "state": item["state"],
            "group": STATES.get(item["state"], item["state"]), "enabled": True, "params": params}
