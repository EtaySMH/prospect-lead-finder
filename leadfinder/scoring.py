"""Lead scoring. Every point carries a human-readable reason. Scores rank
outreach priority only; they are not a claim about anyone's income or
insurance status."""

CATEGORY_POINTS = {
    "Real Estate Broker": (20, "Real estate broker (license-holder, typically self-employed/owner)"),
    "Realtor / Real Estate Agent": (20, "Real estate sales associate (commonly paid as 1099 contractor)"),
    "Self-Employed / Sole Proprietor": (25, "Self-employed / sole proprietor"),
    "Small Business Owner": (20, "Small business owner"),
    "Independent Professional": (20, "Independent professional"),
    "Consultant / Freelancer": (20, "Consultant / freelancer"),
    "1099 Contractor": (25, "1099 contractor"),
}

SOURCE_POINTS = {
    "government": (10, "Name/location from a government license or registry record"),
    "provider": (8, "Record from an authorized data provider"),
    "business-site": (5, "Contact published on the business's own website"),
    "user": (5, "Entered/imported by you"),
}


def score(p: dict, best_phone: dict | None, has_consent: bool, sources: set) -> tuple[int, list[str]]:
    pts, reasons = 0, []

    def add(n, why):
        nonlocal pts
        pts += n
        reasons.append(f"{'+' if n >= 0 else ''}{n} {why}")

    cat = p.get("category") or ""
    if cat in CATEGORY_POINTS:
        add(*CATEGORY_POINTS[cat])
    if p.get("self_employed") == 1 and cat not in ("Self-Employed / Sole Proprietor", "1099 Contractor"):
        add(10, "Source shows self-proprietor / no separate employer")
    if p.get("first_name") and p.get("last_name") and best_phone:
        add(15, "Complete full name + valid matched phone")
    elif not best_phone:
        reasons.append("+0 No usable phone yet (discovery only)")
    if best_phone:
        if best_phone["phone_type"] == "mobile" and best_phone["verification_status"] in ("verified", "provider-supplied"):
            add(15, "Mobile line type verified by provider/lookup")
        elif best_phone["phone_type"] == "mobile":
            add(5, "Number labeled 'cell/mobile' by the source (not independently verified)")
        if best_phone["match_confidence"] == "high":
            add(5, "Phone tied to this person with high confidence")
    if has_consent:
        add(10, "Documented texting consent on file")
    if p.get("city") and p.get("zip"):
        add(5, "Business location known (city + ZIP)")
    best_src = max((SOURCE_POINTS[s] for s in sources if s in SOURCE_POINTS), default=None)
    if best_src:
        add(*best_src)
    return max(0, min(100, pts)), reasons
