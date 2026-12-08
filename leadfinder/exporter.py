"""CSV exports. Files are UTF-8 with BOM + CRLF so Excel opens them cleanly."""
import csv
from datetime import datetime
from pathlib import Path

from . import phones as ph
from .db import Database

QUALIFIED_COLUMNS = ["First Name", "Last Name", "Phone", "City", "State", "ZIP Code", "Occupation",
                     "Business Name", "Prospect Category", "Source URL", "Phone Type", "Phone Status",
                     "Contact Permission Status", "Date Collected", "Lead Score"]
TEXT_READY_EXTRA = ["Consent Obtained", "Consent Method", "Consent Evidence"]
DISCOVERY_COLUMNS = ["First Name", "Last Name", "Address", "City", "State", "ZIP Code", "County", "Occupation",
                     "Business Name", "Brokerage/Employer", "Prospect Category", "License Number",
                     "Website", "Source URL", "Why Not Qualified", "Date Collected", "Lead Score"]
REJECTED_COLUMNS = ["Reason", "First Name", "Last Name", "Raw Name", "Phone (as found)", "City", "State",
                    "ZIP Code", "Business Name", "Source", "Source URL", "Detail", "Date"]


def _where(filters: dict | None):
    """Build a WHERE fragment from GUI filters (all optional)."""
    filters = filters or {}
    clauses, args = [], []
    for col, key in (("p.state", "state"), ("p.city", "city"), ("p.category", "category")):
        if filters.get(key):
            clauses.append(f"LOWER({col})=LOWER(?)"); args.append(filters[key])
    if filters.get("zip"):
        clauses.append("p.zip LIKE ?"); args.append(filters["zip"] + "%")
    if filters.get("occupation"):
        clauses.append("p.occupation LIKE ?"); args.append(f"%{filters['occupation']}%")
    if filters.get("min_score"):
        clauses.append("p.score>=?"); args.append(int(filters["min_score"]))
    if filters.get("source"):
        clauses.append("EXISTS (SELECT 1 FROM provenance v WHERE v.prospect_id=p.id AND v.source_id=?)")
        args.append(filters["source"])
    if filters.get("phone_type"):
        clauses.append("EXISTS (SELECT 1 FROM phones f WHERE f.prospect_id=p.id AND f.phone_type=?)")
        args.append(filters["phone_type"])
    if filters.get("verification"):
        clauses.append("EXISTS (SELECT 1 FROM phones f WHERE f.prospect_id=p.id AND f.verification_status=?)")
        args.append(filters["verification"])
    if filters.get("consent") == "documented consent":
        clauses.append("EXISTS (SELECT 1 FROM phones f JOIN consent c ON c.e164=f.e164 WHERE f.prospect_id=p.id AND c.revoked_at IS NULL)")
    elif filters.get("consent") == "none on file":
        clauses.append("NOT EXISTS (SELECT 1 FROM phones f JOIN consent c ON c.e164=f.e164 WHERE f.prospect_id=p.id AND c.revoked_at IS NULL)")
    if filters.get("status"):
        if filters["status"] == "text-ready":
            clauses.append("p.text_ready=1")
        else:
            clauses.append("p.status=?"); args.append(filters["status"])
    if filters.get("text"):
        clauses.append("(p.first_name||' '||p.last_name||' '||COALESCE(p.business_name,'')||' '||COALESCE(p.brokerage,'')) LIKE ?")
        args.append(f"%{filters['text']}%")
    return (" AND " + " AND ".join(clauses)) if clauses else "", args


def _source_url(db, pid, phone_row):
    if phone_row and phone_row.get("source_url"):
        return phone_row["source_url"]
    r = db.q("SELECT source_url FROM provenance WHERE prospect_id=? ORDER BY last_seen DESC LIMIT 1", (pid,))
    return r[0]["source_url"] if r else ""


def _write(path: Path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
        w.writerow(header)
        for r in rows:
            w.writerow(["" if v is None else v for v in r])
            n += 1
    return n


def export_qualified(db: Database, path: Path, phone_format="10digit", filters=None, text_ready_only=False) -> int:
    where, args = _where(filters)
    if text_ready_only:
        where += " AND p.text_ready=1"
    rows = db.q(f"SELECT p.* FROM prospects p WHERE p.status='qualified'{where} ORDER BY p.score DESC, p.last_name", args)
    seen_phones = set()
    out = []
    for p in rows:
        best, _ = db.best_phone(p["id"])
        if not best or not p["first_name"] or not p["last_name"]:
            continue  # belt and braces: never export incomplete rows
        if best["e164"] in seen_phones:
            continue  # one row per phone number
        seen_phones.add(best["e164"])
        line = [p["first_name"], p["last_name"], ph.format_for_export(best["e164"], phone_format), p["city"], p["state"],
                p["zip"], p["occupation"], p["business_name"] or p["brokerage"], p["category"],
                _source_url(db, p["id"], best), best["phone_type"], best["verification_status"],
                db.consent_status(best["e164"]), (p["created_at"] or "")[:10], p["score"]]
        if text_ready_only:
            c = db.active_consent(best["e164"]) or {}
            line += [c.get("obtained_at", ""), c.get("method", ""), c.get("evidence", "")]
        out.append(line)
    header = QUALIFIED_COLUMNS + (TEXT_READY_EXTRA if text_ready_only else [])
    return _write(path, header, out)


def export_discovery(db: Database, path: Path, filters=None) -> int:
    where, args = _where(filters)
    rows = db.q(f"SELECT p.* FROM prospects p WHERE p.status='discovery'{where} ORDER BY p.score DESC, p.last_name", args)
    out = [[p["first_name"], p["last_name"], p["address"], p["city"], p["state"], p["zip"], p["county"], p["occupation"],
            p["business_name"], p["brokerage"], p["category"], p["license_number"], p["website"],
            _source_url(db, p["id"], None), p["status_note"], (p["created_at"] or "")[:10], p["score"]] for p in rows]
    return _write(path, DISCOVERY_COLUMNS, out)


def export_rejected(db: Database, path: Path) -> int:
    rows = db.q("SELECT * FROM rejected ORDER BY id")
    out = [[r["reason"], r["first_name"], r["last_name"], r["raw_name"], r["phone_raw"], r["city"], r["state"],
            r["zip"], r["business_name"], r["source_id"], r["source_url"], r["detail"], (r["created_at"] or "")[:10]]
           for r in rows]
    return _write(path, REJECTED_COLUMNS, out)


def default_name(kind: str) -> str:
    return f"{kind}_{datetime.now():%Y-%m-%d_%H%M}.csv"
