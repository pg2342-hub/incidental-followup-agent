"""Routing rules. Plain code, so a clinical owner can read and change every line.

close    no finding needs follow-up. The agent closes the case on its own.
routine  the radiologist recommended a next step and no risk flag is up. The agent
         sends the ordering clinician a letter and a task, with an order drafted for
         signature. It never signs or places an order.
hold     a nurse navigator reviews before anything goes out.

Risk flags follow the Fleischner Society 2017 split for a solid nodule: above 8 mm
the next step (CT at 3 months, PET/CT or tissue sampling) is a clinical call, so the
agent holds it. Masses, stated malignancy concern, growth, and findings a physician
was already called about are held too, as is any finding that needs follow-up but
has no recommendation in the report (the gap a navigator exists to catch)."""
import re

TRACKED = {
    "nodule",
    "mass",
    "indeterminate_opacity",
    "mediastinal_or_hilar",
    "aortic",
    "bone",
}
SIZE_LIMIT_MM = 8


def quote_ok(quote: str, report: str) -> bool:
    """A quote counts only if it is in the report (spacing and case ignored)."""
    norm = lambda s: re.sub(r"\s+", " ", s).strip().lower()
    q = norm(quote)
    return bool(q) and q in norm(report)


def large(f: dict) -> bool:
    return f["kind"] == "mass" or bool(re.search(r"\bmass", f["quote"], re.I)) or (f["size_mm"] is not None and f["size_mm"] > SIZE_LIMIT_MM)


def open_findings(ex: dict) -> list:
    """Findings that need follow-up. A finding the report calls stable or known
    closes, unless it is growing, or it is a mass or above the size line: a chest
    radiograph rarely says how long a large finding has been stable, so a nurse
    confirms it is already being followed instead of the agent closing it."""
    return [
        f
        for f in ex.get("findings", [])
        if f["kind"] in TRACKED
        and not f["benign"]
        and (not f["stable_or_known"] or f["growing"] or large(f))
    ]


def route(ex: dict, report: str) -> dict:
    rec = ex.get("recommendation", {})
    bad = [f for f in ex.get("findings", []) if not quote_ok(f["quote"], report)]
    if rec.get("present") and not quote_ok(rec.get("quote", ""), report):
        bad.append(rec)
    if bad:
        # Claude's answer does not match the report word for word: a person reads it.
        return {"route": "hold", "reasons": ["a quote is not in the report"], "has_rec": False}
    has_rec = bool(rec.get("present"))
    if any(f["kind"] == "urgent" for f in ex.get("findings", [])):
        return {"route": "hold", "reasons": ["urgent finding"], "has_rec": has_rec}
    live = open_findings(ex)
    # When the radiologist recommends follow-up, every non-benign finding is checked
    # for risk flags, even one described as stable (a persistent 1.8 cm nodule with a
    # CT suggestion is still above the size line).
    flagged = (
        [f for f in ex.get("findings", []) if not f["benign"]] if has_rec else live
    )
    reasons = []
    if not live and not has_rec:
        return {"route": "close", "reasons": ["no finding needs follow-up"], "has_rec": False}
    for f in flagged:
        if f["kind"] == "mass" or re.search(r"\bmass", f["quote"], re.I):
            reasons.append("mass")
        if f["stable_or_known"] and not f["growing"] and large(f):
            reasons.append("large finding called stable; confirm it is being followed")
        if f["size_mm"] is not None and f["size_mm"] > SIZE_LIMIT_MM:
            reasons.append(f"{f['size_mm']:g} mm, above the {SIZE_LIMIT_MM} mm line")
        if f["malignancy_concern"]:
            reasons.append("radiologist raises malignancy")
        if f["growing"]:
            reasons.append("new or growing")
        if f["kind"] == "aortic":
            reasons.append("aortic finding")
    if ex.get("critical_notification"):
        reasons.append("physician already notified of this finding")
    if not has_rec:
        reasons.append("finding needs follow-up but the report recommends none")
    reasons = list(dict.fromkeys(reasons))
    return {
        "route": "hold" if reasons else "routine",
        "reasons": reasons or ["recommended follow-up, no risk flag"],
        "has_rec": has_rec,
    }
