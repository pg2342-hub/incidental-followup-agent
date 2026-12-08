"""FHIR R4 drafts the agent writes for each case. Nothing here is signed or active:
orders are drafts (intent proposal) for the ordering clinician to sign."""

ACTION_TEXT = {
    "ct_chest": "CT chest, as recommended by radiology",
    "other_imaging": "Follow-up imaging, as recommended by radiology",
    "repeat_radiograph": "Repeat chest radiograph, as recommended by radiology",
    "compare_priors": "Obtain prior chest imaging for comparison",
    "other": "Follow-up, as recommended by radiology",
    "none": "Follow-up imaging to be decided by the care team",
}


def bundle(uid: str, ex: dict, decision: dict) -> dict:
    """Return a FHIR transaction Bundle (as a dict) for one case."""
    patient = {"reference": f"Patient/iu-{uid}"}
    report = {"reference": f"DiagnosticReport/iu-cxr-{uid}"}
    rec = ex.get("recommendation", {})
    action = rec.get("action", "none") if decision["has_rec"] else "none"
    entries = []
    if decision["route"] == "close":
        entries.append(
            {
                "resourceType": "Task",
                "id": f"close-{uid}",
                "status": "completed",
                "intent": "order",
                "code": {"text": "Radiology follow-up screen"},
                "description": "Agent read the report; no finding needs follow-up.",
                "focus": report,
                "for": patient,
                "output": [
                    {
                        "type": {"text": "result"},
                        "valueString": "; ".join(decision["reasons"]),
                    }
                ],
            }
        )
    else:
        quotes = [f["quote"] for f in ex.get("findings", [])]
        sr = {
            "resourceType": "ServiceRequest",
            "id": f"fu-{uid}",
            "status": "draft",
            "intent": "proposal",
            "code": {"text": ACTION_TEXT[action]},
            "subject": patient,
            "reasonReference": [report],
            "note": [{"text": "Radiology: " + (rec.get("quote") or "no recommendation in report")}]
            + [{"text": "Finding: " + q} for q in quotes],
        }
        if rec.get("interval"):
            sr["note"].append({"text": "Interval: " + rec["interval"]})
        entries.append(sr)
        routine = decision["route"] == "routine"
        task = {
            "resourceType": "Task",
            "id": f"task-{uid}",
            "status": "requested",
            "intent": "order",
            "priority": "routine" if routine else "urgent",
            "code": {
                "text": "Review radiology follow-up recommendation"
                if routine
                else "Nurse navigator review"
            },
            "businessStatus": {
                "text": "sent to ordering clinician" if routine else "held for nurse review"
            },
            "description": "; ".join(decision["reasons"]),
            "focus": {"reference": f"ServiceRequest/fu-{uid}"},
            "for": patient,
            "owner": {
                "display": "Ordering clinician" if routine else "Nurse navigator queue"
            },
        }
        entries.append(task)
        if routine:
            entries.append(
                {
                    "resourceType": "Communication",
                    "id": f"letter-{uid}",
                    "status": "preparation",
                    "subject": patient,
                    "about": [report],
                    "recipient": [{"display": "Ordering clinician"}],
                    "payload": [{"contentString": letter(ex, action)}],
                }
            )
    return {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [
            {
                "resource": r,
                "request": {"method": "PUT", "url": f"{r['resourceType']}/{r['id']}"},
            }
            for r in entries
        ],
    }


def letter(ex: dict, action: str) -> str:
    rec = ex.get("recommendation", {})
    finding = ex["findings"][0]["quote"] if ex.get("findings") else "a finding"
    when = f" The suggested timing is {rec['interval']}." if rec.get("interval") else ""
    cond = (
        " The radiologist made this depend on clinical judgment, so please document your decision either way."
        if rec.get("conditional")
        else ""
    )
    return (
        f"Your patient's chest radiograph report notes: \"{finding}\". "
        f"Radiology recommends: \"{rec.get('quote', '').strip()}\".{when}{cond} "
        f"A draft order ({ACTION_TEXT[action].lower()}) is waiting for your signature. "
        "If follow-up is not appropriate, mark the task declined with a reason and the case will close."
    )
