"""SQLite storage, record merging/dedup, and status classification."""
import json
import logging
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import names, phones, scoring

log = logging.getLogger(__name__)

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS prospects (
  id INTEGER PRIMARY KEY,
  first_name TEXT NOT NULL, middle_name TEXT, last_name TEXT NOT NULL,
  person_key TEXT NOT NULL,
  city TEXT, state TEXT, zip TEXT, county TEXT,
  occupation TEXT, business_name TEXT, brokerage TEXT, website TEXT,
  category TEXT, license_number TEXT, license_status TEXT,
  self_employed INTEGER,
  dob TEXT, dob_source TEXT, income TEXT, income_source TEXT,
  status TEXT NOT NULL DEFAULT 'discovery',      -- qualified | discovery
  text_ready INTEGER NOT NULL DEFAULT 0,
  status_note TEXT,
  score INTEGER NOT NULL DEFAULT 0, score_reasons TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_p_key ON prospects(person_key);
CREATE INDEX IF NOT EXISTS ix_p_lic ON prospects(state, license_number);
CREATE INDEX IF NOT EXISTS ix_p_status ON prospects(status);
CREATE TABLE IF NOT EXISTS phones (
  id INTEGER PRIMARY KEY,
  prospect_id INTEGER NOT NULL REFERENCES prospects(id) ON DELETE CASCADE,
  e164 TEXT NOT NULL,
  phone_type TEXT NOT NULL DEFAULT 'unknown',      -- mobile|landline|business|unknown
  type_basis TEXT,                                 -- how phone_type was decided
  verification_status TEXT NOT NULL DEFAULT 'unverified', -- verified|provider-supplied|publicly-listed|unverified
  match_confidence TEXT NOT NULL DEFAULT 'low',    -- high|medium|low
  shared INTEGER NOT NULL DEFAULT 0,               -- same number seen for >1 person (switchboard)
  toll_free INTEGER NOT NULL DEFAULT 0,
  source_id TEXT, source_url TEXT, raw TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(prospect_id, e164)
);
CREATE INDEX IF NOT EXISTS ix_ph_e164 ON phones(e164);
CREATE TABLE IF NOT EXISTS provenance (
  id INTEGER PRIMARY KEY,
  prospect_id INTEGER NOT NULL REFERENCES prospects(id) ON DELETE CASCADE,
  source_id TEXT NOT NULL, source_quality TEXT, source_url TEXT, source_key TEXT,
  first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
  UNIQUE(prospect_id, source_id, source_key)
);
CREATE TABLE IF NOT EXISTS rejected (
  id INTEGER PRIMARY KEY,
  reason TEXT NOT NULL, first_name TEXT, last_name TEXT, raw_name TEXT, phone_raw TEXT,
  city TEXT, state TEXT, zip TEXT, business_name TEXT,
  source_id TEXT, source_url TEXT, run_id INTEGER, detail TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS consent (
  id INTEGER PRIMARY KEY,
  e164 TEXT NOT NULL, prospect_id INTEGER,
  consent_type TEXT NOT NULL DEFAULT 'prior express written consent (SMS marketing)',
  obtained_at TEXT NOT NULL, method TEXT NOT NULL, evidence TEXT NOT NULL,
  recorded_by TEXT, recorded_at TEXT NOT NULL, revoked_at TEXT, revoke_note TEXT
);
CREATE INDEX IF NOT EXISTS ix_consent_e164 ON consent(e164);
CREATE TABLE IF NOT EXISTS suppression (
  e164 TEXT NOT NULL, list_name TEXT NOT NULL, added_at TEXT NOT NULL, note TEXT,
  PRIMARY KEY (e164, list_name)
);
CREATE TABLE IF NOT EXISTS suppression_imports (
  id INTEGER PRIMARY KEY, list_name TEXT, file_name TEXT, count INTEGER, imported_at TEXT
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, source_id TEXT, source_name TEXT, params TEXT,
  started_at TEXT, finished_at TEXT, status TEXT,
  fetched INTEGER DEFAULT 0, new_records INTEGER DEFAULT 0, updated_records INTEGER DEFAULT 0,
  rejected INTEGER DEFAULT 0, duplicates INTEGER DEFAULT 0, phones_added INTEGER DEFAULT 0,
  invalid_phones INTEGER DEFAULT 0, error TEXT
);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""

PHONE_RANK = {"verified": 4, "provider-supplied": 3, "publicly-listed": 2, "unverified": 1}
TYPE_RANK = {"mobile": 3, "unknown": 2, "business": 1, "landline": 0}
CONF_RANK = {"high": 3, "medium": 2, "low": 1}
SUPPRESS_ALL = ("internal_optout",)  # never exported anywhere
CARRIER_BASES = ("provider carrier lookup", "carrier lookup")


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(prospects)")}
            if "address" not in cols:  # upgrade older databases in place
                self.conn.execute("ALTER TABLE prospects ADD COLUMN address TEXT")
            self.conn.commit()

    def close(self):
        self.conn.close()

    def q(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def x(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            return cur

    def commit(self):
        with self.lock:
            self.conn.commit()

    # ---------------------------------------------------------------- runs
    def start_run(self, source_id, source_name, params) -> int:
        cur = self.x("INSERT INTO runs(source_id,source_name,params,started_at,status) VALUES(?,?,?,?,?)",
                     (source_id, source_name, json.dumps(params), now(), "running"))
        self.commit()
        return cur.lastrowid

    def finish_run(self, run_id, status, counters: dict, error=None):
        sets = ", ".join(f"{k}=?" for k in counters)
        self.x(f"UPDATE runs SET finished_at=?, status=?, error=?{', ' + sets if sets else ''} WHERE id=?",
               (now(), status, error, *counters.values(), run_id))
        self.commit()

    # ------------------------------------------------------------- ingest
    def reject(self, reason, rec: dict, run_id=None, phone_raw=None, detail=None):
        self.x("""INSERT INTO rejected(reason,first_name,last_name,raw_name,phone_raw,city,state,zip,
                  business_name,source_id,source_url,run_id,detail,created_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (reason, rec.get("first_name"), rec.get("last_name"), rec.get("raw_name"), phone_raw,
                rec.get("city"), rec.get("state"), rec.get("zip"), rec.get("business_name"),
                rec.get("source_id"), rec.get("source_url"), run_id, detail, now()))

    def _find_existing(self, rec, key):
        st = (rec.get("state") or "").upper()
        if rec.get("license_number"):
            r = self.q("SELECT * FROM prospects WHERE state=? AND license_number=?", (st, rec["license_number"]))
            if r:
                return r[0]
        cands = self.q("SELECT * FROM prospects WHERE person_key=?", (key,))
        if rec.get("license_number"):
            # a different license number in the same state means a different person
            cands = [c for c in cands if not (c["license_number"] and c["license_number"] != rec["license_number"]
                                              and (c["state"] or "").upper() == st)]
        if not cands:
            return None
        z = (rec.get("zip") or "")[:5]
        city = (rec.get("city") or "").lower()
        biz = (rec.get("brokerage") or rec.get("business_name") or "").lower()
        # Try progressively looser matches; if a level matches several different
        # people, stop and don't guess (the record is kept separate instead).
        levels = [
            lambda c: z and (c["zip"] or "")[:5] == z,
            lambda c: biz and (c["brokerage"] or c["business_name"]) and
                      _tok_overlap(biz, (c["brokerage"] or c["business_name"]).lower()) >= 0.5,
            lambda c: city and (c["city"] or "").lower() == city and (not st or (c["state"] or "").upper() == st),
        ]
        for test in levels:
            hits = [c for c in cands if test(c)]
            if len(hits) == 1:
                return hits[0]
            if len(hits) > 1:
                return None
        # phone-based: same name and same phone already stored
        for ph in rec.get("phones") or []:
            p = phones.parse(ph.get("raw"))
            if p and p.valid:
                r = self.q("""SELECT p.* FROM prospects p JOIN phones f ON f.prospect_id=p.id
                              WHERE f.e164=? AND p.person_key=?""", (p.e164, key))
                if r:
                    return r[0]
        # Same name, no location info on the incoming record and exactly one candidate
        if len(cands) == 1 and not (z or city):
            return cands[0]
        return None

    def ingest(self, rec: dict, run_id: int, counters: dict, seen_in_run: set) -> int | None:
        """Insert or merge one candidate record. Returns prospect id or None if rejected."""
        rec = {k: (v.strip() if isinstance(v, str) else v) for k, v in rec.items()}
        if rec.get("_unmatched"):
            counters["rejected"] += 1
            self.reject("unmatched: phone published with no identifiable person", rec, run_id,
                        phone_raw="; ".join(p.get("raw", "") for p in rec.get("phones") or []))
            return None
        first, last = rec.get("first_name"), rec.get("last_name")
        if not (first and last):
            parsed = names.split_name(rec.get("raw_name") or "")
            if parsed:
                first, middle, last = parsed
                rec.setdefault("middle_name", middle)
        else:
            parsed = names.split_name(f"{first} {last}")
            if parsed:
                first, _, last = parsed
        if not (first and last):
            counters["rejected"] += 1
            self.reject("incomplete: no individual first+last name", rec, run_id,
                        phone_raw="; ".join(p.get("raw", "") for p in rec.get("phones") or []))
            return None
        rec["first_name"], rec["last_name"] = first, last
        key = names.person_key(first, last)
        if rec.get("state"):
            rec["state"] = rec["state"].upper()[:2]
        if rec.get("zip"):
            rec["zip"] = "".join(ch for ch in str(rec["zip"]) if ch.isdigit())[:9]
            rec["zip"] = rec["zip"][:5] if len(rec["zip"]) != 9 else rec["zip"][:5] + "-" + rec["zip"][5:]

        dedupe_key = (rec.get("source_id"), rec.get("license_number") or key + "|" + (rec.get("zip") or "")[:5])
        if dedupe_key in seen_in_run:
            counters["duplicates"] += 1
            self.reject("duplicate within batch", rec, run_id, detail="same person appeared twice in one run")
            # still allow extra phones from the duplicate to merge below
        seen_in_run.add(dedupe_key)

        ts = now()
        existing = self._find_existing(rec, key)
        fields = ["middle_name", "address", "city", "state", "zip", "county", "occupation", "business_name", "brokerage",
                  "website", "category", "license_number", "license_status", "self_employed"]
        if existing is None:
            cols = ["first_name", "last_name", "person_key", *fields, "created_at", "updated_at"]
            vals = [first, last, key, *[rec.get(f) for f in fields], ts, ts]
            if rec.get("dob") and rec.get("dob_source"):
                cols += ["dob", "dob_source"]; vals += [rec["dob"], rec["dob_source"]]
            if rec.get("income") and rec.get("income_source"):
                cols += ["income", "income_source"]; vals += [rec["income"], rec["income_source"]]
            cur = self.x(f"INSERT INTO prospects({','.join(cols)}) VALUES({','.join('?' * len(cols))})", vals)
            pid = cur.lastrowid
            counters["new_records"] += 1
        else:
            pid = existing["id"]
            gov = rec.get("source_quality") == "government"
            upd = {}
            for f in fields:
                v = rec.get(f)
                if v in (None, ""):
                    continue
                if existing[f] in (None, "") or (gov and f in ("address", "city", "state", "zip", "county", "license_status", "category")):
                    if existing[f] != v:
                        upd[f] = v
            if upd:
                upd["updated_at"] = ts
                self.x(f"UPDATE prospects SET {', '.join(k + '=?' for k in upd)} WHERE id=?", (*upd.values(), pid))
                counters["updated_records"] += 1
            prov = self.q("SELECT 1 FROM provenance WHERE prospect_id=? AND source_id=?", (pid, rec.get("source_id")))
            if not prov:
                counters["duplicates"] += 1  # same person from a second source: merged, not duplicated

        self.x("""INSERT INTO provenance(prospect_id,source_id,source_quality,source_url,source_key,first_seen,last_seen)
                  VALUES(?,?,?,?,?,?,?) ON CONFLICT(prospect_id,source_id,source_key)
                  DO UPDATE SET last_seen=excluded.last_seen, source_url=excluded.source_url""",
               (pid, rec.get("source_id"), rec.get("source_quality"), rec.get("source_url"),
                rec.get("license_number") or rec.get("source_url") or "", ts, ts))

        for ph in rec.get("phones") or []:
            self._add_phone(pid, rec, ph, run_id, counters)
        if rec.get("consent"):
            c = rec["consent"]
            for ph in rec.get("phones") or []:
                p = phones.parse(ph.get("raw"))
                if p and p.valid:
                    self.add_consent(p.e164, c["obtained_at"], c["method"], c["evidence"], c.get("recorded_by", "import"), pid)
        self.reclassify(pid)
        return pid

    def _add_phone(self, pid, rec, ph, run_id, counters):
        raw = ph.get("raw", "")
        ptype = ph.get("type") or "unknown"
        if ptype == "fax":
            return
        p = phones.parse(raw)
        if p is None:
            return
        if not p.valid:
            counters["invalid_phones"] += 1
            self.reject(f"malformed phone: {p.reason}", rec, run_id, phone_raw=raw)
            return
        ts = now()
        cur = self.q("SELECT * FROM phones WHERE prospect_id=? AND e164=?", (pid, p.e164))
        status = ph.get("status") or "unverified"
        conf = ph.get("match_confidence") or "low"
        if p.toll_free:
            ptype, basis = "business", "toll-free number"
        else:
            basis = ph.get("type_basis") or ("source label" if ptype != "unknown" else None)
        if cur:
            c = cur[0]
            counters["duplicates"] += 0  # same number re-seen for same person isn't a new duplicate record
            upd = {}
            if PHONE_RANK.get(status, 0) > PHONE_RANK.get(c["verification_status"], 0):
                upd["verification_status"] = status
            if c["phone_type"] == "unknown" and ptype != "unknown":
                upd["phone_type"], upd["type_basis"] = ptype, basis
            if CONF_RANK.get(conf, 0) > CONF_RANK.get(c["match_confidence"], 0):
                upd["match_confidence"] = conf
            if upd:
                upd["updated_at"] = ts
                self.x(f"UPDATE phones SET {', '.join(k + '=?' for k in upd)} WHERE id=?", (*upd.values(), c["id"]))
            return
        # Same number already attached to a different person => shared line (office/switchboard)
        others = self.q("""SELECT f.id, f.prospect_id, p.person_key FROM phones f JOIN prospects p ON p.id=f.prospect_id
                           WHERE f.e164=? AND f.prospect_id<>?""", (p.e164, pid))
        key = names.person_key(rec["first_name"], rec["last_name"])
        shared = any(o["person_key"] != key for o in others)
        if shared:
            for o in others:
                self.x("UPDATE phones SET shared=1, phone_type=CASE WHEN phone_type IN ('unknown','mobile') AND type_basis IS NOT 'provider' THEN 'business' ELSE phone_type END, type_basis=COALESCE(type_basis,'shared by multiple people') WHERE id=?", (o["id"],))
                self.reclassify(o["prospect_id"])
            if ptype in ("unknown",):
                ptype, basis = "business", "shared by multiple people"
            counters["duplicates"] += 1
            self.reject("unmatched: phone shared by multiple people (office/switchboard)", rec, run_id,
                        phone_raw=raw, detail=f"also listed for {len(others)} other record(s)")
        self.x("""INSERT INTO phones(prospect_id,e164,phone_type,type_basis,verification_status,match_confidence,
                  shared,toll_free,source_id,source_url,raw,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (pid, p.e164, ptype, basis, status, conf, 1 if shared else 0, 1 if p.toll_free else 0,
                rec.get("source_id"), ph.get("source_url") or rec.get("source_url"), raw, ts, ts))
        counters["phones_added"] += 1

    # ------------------------------------------------------ consent / DNC
    def add_consent(self, e164, obtained_at, method, evidence, recorded_by="user", prospect_id=None):
        if not (obtained_at and method and evidence):
            raise ValueError("Consent needs date obtained, method and evidence")
        exists = self.q("SELECT 1 FROM consent WHERE e164=? AND obtained_at=? AND revoked_at IS NULL", (e164, obtained_at))
        if not exists:
            self.x("""INSERT INTO consent(e164,prospect_id,obtained_at,method,evidence,recorded_by,recorded_at)
                      VALUES(?,?,?,?,?,?,?)""", (e164, prospect_id, obtained_at, method, evidence, recorded_by, now()))
        self._reclassify_phone(e164)

    def revoke_consent(self, e164, note="opt-out"):
        self.x("UPDATE consent SET revoked_at=?, revoke_note=? WHERE e164=? AND revoked_at IS NULL", (now(), note, e164))
        self.x("INSERT OR IGNORE INTO suppression(e164,list_name,added_at,note) VALUES(?,?,?,?)",
               (e164, "internal_optout", now(), note))
        self._reclassify_phone(e164)

    def import_suppression(self, list_name, numbers, file_name="") -> tuple[int, int]:
        ok = bad = 0
        ts = now()
        for raw in numbers:
            p = phones.parse(raw)
            if p and p.valid:
                self.x("INSERT OR IGNORE INTO suppression(e164,list_name,added_at) VALUES(?,?,?)", (p.e164, list_name, ts))
                ok += 1
            elif raw and raw.strip():
                bad += 1
        self.x("INSERT INTO suppression_imports(list_name,file_name,count,imported_at) VALUES(?,?,?,?)",
               (list_name, file_name, ok, ts))
        self.commit()
        self.reclassify_all()
        return ok, bad

    def last_dnc_import(self):
        r = self.q("SELECT MAX(imported_at) m FROM suppression_imports WHERE list_name IN ('federal_dnc','state_dnc')")
        return r[0]["m"] if r and r[0]["m"] else None

    def _reclassify_phone(self, e164):
        for r in self.q("SELECT DISTINCT prospect_id FROM phones WHERE e164=?", (e164,)):
            self.reclassify(r["prospect_id"])
        self.commit()

    # ------------------------------------------------------ classification
    dnc_required_days = 31
    require_carrier_mobile = False
    require_mobile = False

    def best_phone(self, pid):
        rows = [dict(r) for r in self.q("SELECT * FROM phones WHERE prospect_id=?", (pid,))]
        good = [r for r in rows if not r["shared"] and not r["toll_free"] and r["match_confidence"] in ("high", "medium")]
        good = [r for r in good if not self.is_suppressed(r["e164"], SUPPRESS_ALL)]
        if not good:
            return None, rows
        good.sort(key=lambda r: (PHONE_RANK.get(r["verification_status"], 0), TYPE_RANK.get(r["phone_type"], 0),
                                 CONF_RANK.get(r["match_confidence"], 0)), reverse=True)
        return good[0], rows

    def is_suppressed(self, e164, lists=None):
        if lists:
            r = self.q(f"SELECT list_name FROM suppression WHERE e164=? AND list_name IN ({','.join('?' * len(lists))})",
                       (e164, *lists))
        else:
            r = self.q("SELECT list_name FROM suppression WHERE e164=?", (e164,))
        return [x["list_name"] for x in r]

    def active_consent(self, e164):
        r = self.q("SELECT * FROM consent WHERE e164=? AND revoked_at IS NULL ORDER BY obtained_at DESC LIMIT 1", (e164,))
        return dict(r[0]) if r else None

    def consent_status(self, e164):
        if self.is_suppressed(e164, SUPPRESS_ALL):
            return "opted out"
        if self.active_consent(e164):
            return "documented consent"
        if self.q("SELECT 1 FROM consent WHERE e164=? AND revoked_at IS NOT NULL", (e164,)):
            return "revoked"
        return "none on file"

    def reclassify(self, pid):
        p = self.q("SELECT * FROM prospects WHERE id=?", (pid,))
        if not p:
            return
        p = dict(p[0])
        best, allp = self.best_phone(pid)
        notes = []
        status, text_ready = "discovery", 0
        consent = None
        if best:
            dnc_lists = self.is_suppressed(best["e164"])
            carrier_ok = (not self.require_carrier_mobile) or best["type_basis"] in CARRIER_BASES
            if dnc_lists:
                notes.append("number on suppression list: " + ", ".join(dnc_lists))
            elif best["phone_type"] in ("landline", "business"):
                notes.append(f"not textable: line type is {best['phone_type']}")
            elif (self.require_mobile or self.require_carrier_mobile) and best["phone_type"] != "mobile":
                notes.append("line type unknown — your settings require a confirmed mobile")
            elif not carrier_ok:
                notes.append("mobile per source label only — carrier check required by your settings")
            else:
                status = "qualified"
            consent = self.active_consent(best["e164"])
            if status == "qualified":
                blockers = []
                if not consent:
                    blockers.append("no documented texting consent")
                if best["phone_type"] in ("landline", "business"):
                    blockers.append(f"line type is {best['phone_type']}")
                if self.dnc_required_days:
                    last = self.last_dnc_import()
                    if not last:
                        blockers.append("no Do-Not-Call list imported")
                    elif datetime.fromisoformat(last) < datetime.now(timezone.utc) - timedelta(days=self.dnc_required_days):
                        blockers.append(f"DNC list older than {self.dnc_required_days} days")
                if blockers:
                    notes.append("not text-ready: " + "; ".join(blockers))
                else:
                    text_ready = 1
        else:
            if not allp:
                notes.append("missing phone number")
            elif all(r["shared"] for r in allp):
                notes.append("only shared office/switchboard numbers found")
            elif any(r["match_confidence"] == "low" for r in allp):
                notes.append("phone found but not reliably matched to this person")
            else:
                notes.append("no usable phone")
        srcs = {r["source_quality"] for r in self.q("SELECT source_quality FROM provenance WHERE prospect_id=?", (pid,))}
        sc, reasons = scoring.score(p, best, bool(consent), srcs)
        self.x("""UPDATE prospects SET status=?, text_ready=?, status_note=?, score=?, score_reasons=? WHERE id=?""",
               (status, text_ready, "; ".join(notes), sc, "\n".join(reasons), pid))

    def reclassify_all(self, progress=None):
        ids = [r["id"] for r in self.q("SELECT id FROM prospects")]
        for i, pid in enumerate(ids):
            self.reclassify(pid)
            if progress and i % 500 == 0:
                progress(i, len(ids))
        self.commit()

    # --------------------------------------------------------------- stats
    def stats(self) -> dict:
        one = lambda sql, a=(): self.q(sql, a)[0][0] or 0
        s = {
            "total": one("SELECT COUNT(*) FROM prospects"),
            "qualified": one("SELECT COUNT(*) FROM prospects WHERE status='qualified'"),
            "text_ready": one("SELECT COUNT(*) FROM prospects WHERE text_ready=1"),
            "missing_phone": one("SELECT COUNT(*) FROM prospects p WHERE NOT EXISTS (SELECT 1 FROM phones f WHERE f.prospect_id=p.id)"),
            "invalid_phones": one("SELECT COUNT(*) FROM rejected WHERE reason LIKE 'malformed phone%'"),
            "duplicates": one("SELECT COALESCE(SUM(duplicates),0) FROM runs"),
            "rejected": one("SELECT COUNT(*) FROM rejected"),
        }
        s["by_state"] = [tuple(r) for r in self.q("SELECT COALESCE(state,'?'), COUNT(*) FROM prospects GROUP BY 1 ORDER BY 2 DESC LIMIT 15")]
        s["by_occupation"] = [tuple(r) for r in self.q("SELECT COALESCE(category,occupation,'?'), COUNT(*) FROM prospects GROUP BY 1 ORDER BY 2 DESC LIMIT 15")]
        s["by_source"] = [tuple(r) for r in self.q("SELECT source_id, COUNT(DISTINCT prospect_id) FROM provenance GROUP BY 1 ORDER BY 2 DESC")]
        return s


def _tok_overlap(a, b):
    ta = {t for t in a.replace(",", " ").split() if len(t) > 2}
    tb = {t for t in b.replace(",", " ").split() if len(t) > 2}
    if not ta or not tb:
        return 0
    return len(ta & tb) / min(len(ta), len(tb))
