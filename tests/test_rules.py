import json

from fhir.resources.R4B.bundle import Bundle

from followup import fhir, prefilter, rules

REPORT = "FINDINGS: There is a 7 mm nodule in the left base.\nIMPRESSION: Recommend CT scan for further evaluation."


def ex(**kw):
    f = {
        "quote": "7 mm nodule",
        "kind": "nodule",
        "size_mm": 7,
        "benign": False,
        "stable_or_known": False,
        "growing": False,
        "malignancy_concern": False,
    }
    f.update(kw.pop("finding", {}))
    rec = {
        "present": True,
        "quote": "Recommend CT scan for further evaluation.",
        "action": "ct_chest",
        "conditional": False,
        "interval": "",
    }
    rec.update(kw.pop("rec", {}))
    return {"findings": [f], "recommendation": rec, "critical_notification": kw.pop("crit", False)}


def test_small_nodule_with_recommendation_is_routine():
    assert rules.route(ex(), REPORT)["route"] == "routine"


def test_large_nodule_is_held():
    d = rules.route(ex(finding={"size_mm": 9}), REPORT)
    assert d["route"] == "hold" and any("8 mm" in r for r in d["reasons"])


def test_gap_is_held():
    d = rules.route(ex(rec={"present": False, "quote": "", "action": "none"}), REPORT)
    assert d["route"] == "hold"
    assert "finding needs follow-up but the report recommends none" in d["reasons"]


def test_benign_without_recommendation_closes():
    e = ex(finding={"benign": True}, rec={"present": False, "quote": "", "action": "none"})
    assert rules.route(e, REPORT)["route"] == "close"


def test_invented_quote_is_held():
    d = rules.route(ex(finding={"quote": "spiculated mass"}), REPORT)
    assert d["route"] == "hold"


def test_recommendation_quote_must_be_in_report():
    e = ex(rec={"quote": "Recommend PET."})
    assert rules.route(e, REPORT)["reasons"] == ["a quote is not in the report"]


def test_bad_quote_on_benign_finding_is_held():
    e = ex(finding={"benign": True, "quote": "calcified granuloma"}, rec={"present": False, "quote": "", "action": "none"})
    assert rules.route(e, REPORT)["route"] == "hold"


def test_urgent_finding_is_held():
    e = ex(finding={"kind": "urgent", "quote": "7 mm nodule"})
    assert rules.route(e, REPORT)["reasons"] == ["urgent finding"]


def test_prefilter_catches_fractures_and_free_air():
    assert prefilter.needs_model({"findings": "Age-indeterminate wedge compression of T8.", "impression": ""})
    assert prefilter.needs_model({"findings": "", "impression": "Lucency under the right hemidiaphragm may represent free air."})


def test_critical_notification_is_held():
    assert rules.route(ex(crit=True), REPORT)["route"] == "hold"


def test_prefilter_skips_plain_normal():
    assert not prefilter.needs_model({"findings": "Heart size normal. Lungs are clear.", "impression": "Normal chest"})
    assert prefilter.needs_model({"findings": "Lungs clear.", "impression": "No nodules or masses."})


def test_bundles_are_valid_fhir_r4():
    for e, report in ((ex(), REPORT), (ex(finding={"size_mm": 12}), REPORT)):
        d = rules.route(e, report)
        Bundle.model_validate(json.loads(json.dumps(fhir.bundle("1", e, d))))
    e = ex(finding={"benign": True}, rec={"present": False, "quote": "", "action": "none"})
    Bundle.model_validate(fhir.bundle("2", e, rules.route(e, REPORT)))


def test_routine_order_is_a_draft_proposal():
    b = fhir.bundle("1", ex(), rules.route(ex(), REPORT))
    sr = [e["resource"] for e in b["entry"] if e["resource"]["resourceType"] == "ServiceRequest"][0]
    assert sr["status"] == "draft" and sr["intent"] == "proposal"


def test_growing_overrides_stable_when_recommended():
    e = ex(finding={"stable_or_known": True, "growing": True, "kind": "mediastinal_or_hilar", "size_mm": None})
    assert rules.route(e, REPORT)["route"] == "hold"


def test_stable_large_nodule_with_recommendation_is_held():
    e = ex(finding={"stable_or_known": True, "size_mm": 18})
    assert rules.route(e, REPORT)["route"] == "hold"


def test_stable_small_nodule_without_recommendation_closes():
    e = ex(finding={"stable_or_known": True, "size_mm": 5}, rec={"present": False, "quote": "", "action": "none"})
    assert rules.route(e, REPORT)["route"] == "close"


def test_stable_large_nodule_without_recommendation_is_held():
    e = ex(finding={"stable_or_known": True, "size_mm": 15}, rec={"present": False, "quote": "", "action": "none"})
    d = rules.route(e, REPORT)
    assert d["route"] == "hold" and any("called stable" in r for r in d["reasons"])
