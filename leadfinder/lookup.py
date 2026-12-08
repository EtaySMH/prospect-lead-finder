"""OPTIONAL paid line-type lookup via Twilio Lookup v2 (Line Type Intelligence).
Only runs if you add your own Twilio credentials in Settings. Twilio bills
per lookup; check current pricing on twilio.com before running in bulk."""
import requests

URL = "https://lookups.twilio.com/v2/PhoneNumbers/{}?Fields=line_type_intelligence"
MAP = {"mobile": "mobile", "landline": "landline", "fixedVoip": "landline", "nonFixedVoip": "unknown",
       "tollFree": "business", "voip": "unknown"}


def lookup_line_types(db, settings, control, emit, limit=200):
    sid, tok = settings.get("twilio_account_sid"), settings.get("twilio_auth_token")
    if not (sid and tok):
        emit("Twilio credentials not set (Settings). Line-type lookup is an optional paid feature.")
        return 0
    rows = db.q("""SELECT f.id, f.e164, f.prospect_id FROM phones f
                   WHERE f.shared=0 AND f.toll_free=0 AND f.match_confidence IN ('high','medium')
                   AND f.phone_type IN ('unknown','mobile')
                   AND COALESCE(f.type_basis,'') NOT IN ('provider carrier lookup','carrier lookup')
                   AND NOT EXISTS (SELECT 1 FROM suppression s WHERE s.e164=f.e164)
                   ORDER BY f.id DESC LIMIT ?""", (limit,))
    done = 0
    for r in rows:
        if control.checkpoint():
            break
        resp = requests.get(URL.format(r["e164"]), auth=(sid, tok), timeout=20)
        if resp.status_code != 200:
            emit(f"Lookup failed for {r['e164']}: HTTP {resp.status_code} {resp.text[:120]}")
            if resp.status_code in (401, 403):
                break
            continue
        lti = (resp.json() or {}).get("line_type_intelligence") or {}
        t = MAP.get(lti.get("type") or "", "unknown")
        db.x("UPDATE phones SET phone_type=?, type_basis='carrier lookup', verification_status='verified' WHERE id=?",
             (t, r["id"]))
        db.reclassify(r["prospect_id"])
        done += 1
    db.commit()
    emit(f"Line-type lookup finished: {done} number(s) checked")
    return done
