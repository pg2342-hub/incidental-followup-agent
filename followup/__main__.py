"""python -m followup <command>

screen          code filter over every report (no model calls)
extract MODE    Claude batch. MODE: sample (labeled set once), final (labeled set x3), full (every report the filter passes)
route           apply the rules to the latest extractions, write cases and FHIR drafts
score           compare routes with the hand labels and the source's MeSH codes
"""
import csv
import json
import sys
from collections import Counter
from pathlib import Path

from followup import extract, fhir, prefilter, rules

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "indiana_reports.csv"
RES = ROOT / "results"
LABELS = ROOT / "labels" / "hand_labels.csv"


def reports() -> dict:
    with open(DATA, newline="", encoding="utf-8") as f:
        return {r["uid"]: r for r in csv.DictReader(f)}


def labels() -> dict:
    with open(LABELS, newline="", encoding="utf-8") as f:
        return {r["uid"]: r for r in csv.DictReader(f)}


def load_jsonl(p: Path) -> dict:
    if not p.exists():
        return {}
    out = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            j = json.loads(line)
            out[j["key"]] = j["extraction"]
    return out


def save_jsonl(p: Path, d: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        for k in sorted(d, key=lambda s: (int(s.split("#")[0]), s)):
            f.write(json.dumps({"key": k, "extraction": d[k]}, sort_keys=True) + "\n")


def full_text(r: dict) -> str:
    return extract.report_text(r)


def cmd_screen() -> None:
    reps = reports()
    passed = [u for u, r in reps.items() if prefilter.needs_model(r)]
    RES.mkdir(exist_ok=True)
    (RES / "screen.json").write_text(
        json.dumps({"total": len(reps), "to_model": sorted(passed, key=int)}, indent=1)
    )
    print(f"{len(reps)} reports; {len(passed)} to the model; {len(reps) - len(passed)} closed by code")


def cmd_extract(mode: str) -> None:
    reps = reports()
    runs_log = RES / "runs.jsonl"
    if mode in ("sample", "final"):
        uids = sorted(labels(), key=int)
        n = 1 if mode == "sample" else 3
        keys = [f"{u}#{i}" for u in uids for i in range(1, n + 1)]
        out = extract.run_batch(reps, keys, f"labeled-{mode}", runs_log)
        save_jsonl(RES / f"labeled_{mode}.jsonl", out)
    elif mode == "full":
        passed = json.loads((RES / "screen.json").read_text())["to_model"]
        done = load_jsonl(RES / "extractions.jsonl")
        todo = [u for u in passed if u not in done]
        if todo:
            done.update(extract.run_batch(reps, todo, "full", runs_log))
        save_jsonl(RES / "extractions.jsonl", done)
    else:
        sys.exit(f"unknown mode {mode}")


def decide(uid: str, ex: dict | None, reps: dict) -> dict:
    if ex is None:
        return {"route": "close", "reasons": ["closed by code filter, no model call"], "has_rec": False}
    return rules.route(ex, full_text(reps[uid]))


def cmd_route() -> None:
    reps = reports()
    exs = load_jsonl(RES / "extractions.jsonl")
    screen = json.loads((RES / "screen.json").read_text())
    passed = set(screen["to_model"])
    missing = [u for u in passed if u not in exs]
    cases = []
    bundles = []
    for uid in sorted(reps, key=int):
        ex = exs.get(uid) if uid in passed else None
        if uid in passed and ex is None:
            d = {"route": "hold", "reasons": ["model answer missing"], "has_rec": False}
        else:
            d = decide(uid, ex, reps)
        cases.append({"uid": uid, "by": "model" if uid in passed else "code", **d, "extraction": ex})
        if ex is not None and d["route"] != "close":
            bundles.append(fhir.bundle(uid, ex, d))
    with open(RES / "cases.jsonl", "w", encoding="utf-8") as f:
        for c in cases:
            f.write(json.dumps(c, sort_keys=True) + "\n")
    with open(RES / "fhir_bundles.ndjson", "w", encoding="utf-8") as f:
        for b in bundles:
            f.write(json.dumps(b, sort_keys=True) + "\n")
    print(Counter(c["route"] for c in cases), "missing", len(missing))


def mesh_open(r: dict) -> bool:
    """Source MeSH coding says nodule or mass (coders' terms, independent of us)."""
    heads = {t.split("/")[0].strip() for t in r["MeSH"].split(";")}
    return bool(heads & {"Nodule", "Mass"})


def cmd_score() -> None:
    reps = reports()
    labs = labels()
    summary = {}
    for mode, n in (("sample", 1), ("final", 3)):
        exs = load_jsonl(RES / f"labeled_{mode}.jsonl")
        if not exs:
            continue
        rows = []
        for uid, lab in labs.items():
            got = []
            for i in range(1, n + 1):
                ex = exs.get(f"{uid}#{i}")
                if uid not in reps:
                    continue
                if not prefilter.needs_model(reps[uid]):
                    got.append("close")
                elif ex is None:
                    got.append("missing")
                else:
                    got.append(rules.route(ex, full_text(reps[uid]))["route"])
            rows.append({"uid": uid, "label": lab["route"], "got": got, "note": lab["note"]})
        runs = [(r["label"], g) for r in rows for g in r["got"]]
        agree = sum(a == g for a, g in runs)
        # The miss that matters: a case that needed a person (routine or hold) closed silently.
        silent = sum(a != "close" and g == "close" for a, g in runs)
        held_ok = sum(a == "hold" and g == "hold" for a, g in runs)
        summary[mode] = {
            "cases": len(rows),
            "runs": len(runs),
            "agree": agree,
            "silent_misses": silent,
            "hold_caught": held_ok,
            "hold_runs": sum(a == "hold" for a, _ in runs),
            "confusion": dict(Counter(f"{a}->{g}" for a, g in runs)),
            "disagreements": [r for r in rows if any(g != r["label"] for g in r["got"])],
        }
    cases_path = RES / "cases.jsonl"
    cases = [json.loads(line) for line in cases_path.read_text().splitlines()] if cases_path.exists() else []
    by = {c["uid"]: c for c in cases}
    mesh = [u for u, r in reps.items() if mesh_open(r)]
    summary["corpus"] = {} if not cases else {
        "reports": len(cases),
        "routes": dict(Counter(c["route"] for c in cases)),
        "closed_by_code": sum(c["by"] == "code" for c in cases),
        "hold_reasons": dict(
            Counter(x for c in cases if c["route"] == "hold" for x in c["reasons"])
        ),
        "gap_no_recommendation": sum(
            "finding needs follow-up but the report recommends none" in c["reasons"] for c in cases
        ),
        "mesh_nodule_or_mass": len(mesh),
        "mesh_routes": dict(Counter(by[u]["route"] for u in mesh)),
    }
    runs_log = RES / "runs.jsonl"
    if runs_log.exists():
        summary["api_cost_usd"] = round(
            sum(json.loads(x)["cost_usd"] for x in runs_log.read_text().splitlines() if x.strip()), 2
        )
    (RES / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True))
    print(json.dumps({k: v for k, v in summary.items() if k != "sample" and k != "final"}, indent=1))
    for m in ("sample", "final"):
        if m in summary:
            s = summary[m]
            print(m, {k: s[k] for k in ("cases", "runs", "agree", "silent_misses", "hold_caught", "hold_runs", "confusion")})


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == "screen":
        cmd_screen()
    elif cmd == "extract":
        cmd_extract(sys.argv[2])
    elif cmd == "route":
        cmd_route()
    elif cmd == "score":
        cmd_score()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
