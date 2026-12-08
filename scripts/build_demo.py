"""Build docs/index.html and docs/cases.json from the committed results.

    python scripts/build_demo.py

Reads data/indiana_reports.csv, results/cases.jsonl, results/summary.json and
results/labeled_final.jsonl. Every number on the page comes from those files.
"""

from __future__ import annotations

import csv
import html
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from followup import fhir, prefilter, rules  # noqa: E402

R = ROOT / "results"
DOCS = ROOT / "docs"
REPO = "incidental-followup-agent"
GAP = "finding needs follow-up but the report recommends none"

CSS = (Path(__file__).with_name("starter.css")).read_text()


def reports() -> dict:
    with open(ROOT / "data" / "indiana_reports.csv", newline="", encoding="utf-8") as f:
        return {r["uid"]: r for r in csv.DictReader(f)}


def short_reason(r: str) -> str:
    if "above the 8 mm line" in r:
        return "above 8 mm"
    return {
        GAP: "no recommendation written",
        "physician already notified of this finding": "physician already called",
        "radiologist raises malignancy": "malignancy raised",
        "new or growing": "new or growing",
        "large finding called stable; confirm it is being followed": "large, called stable",
        "recommended follow-up, no risk flag": "recommended, no risk flag",
        "a quote is not in the report": "quote not in report",
        "urgent finding": "urgent finding",
    }.get(r, r)


def cases_json(reps: dict, cases: list) -> list:
    out = []
    for c in cases:
        if c["route"] == "close":
            continue
        ex = c["extraction"]
        r = reps[c["uid"]]
        b = fhir.bundle(c["uid"], ex, c)
        letter = next(
            (
                e["resource"]["payload"][0]["contentString"]
                for e in b["entry"]
                if e["resource"]["resourceType"] == "Communication"
            ),
            "",
        )
        first = (rules.open_findings(ex) or ex["findings"] or [{"quote": ex["recommendation"]["quote"]}])[0]
        out.append(
            {
                "uid": c["uid"],
                "route": c["route"],
                "gap": GAP in c["reasons"],
                "reasons": [short_reason(x) for x in c["reasons"]],
                "title": first["quote"],
                "findings": r["findings"],
                "impression": r["impression"],
                "quotes": [f["quote"] for f in ex["findings"]],
                "rec": ex["recommendation"]["quote"] if c["has_rec"] else "",
                "letter": letter,
                "fhir": b,
            }
        )
    order = {"hold": 0, "routine": 1}
    out.sort(key=lambda x: (order[x["route"]], not x["gap"], int(x["uid"])))
    return out


def eval_rows(reps: dict) -> tuple[list, dict]:
    labs = {}
    with open(ROOT / "labels" / "hand_labels.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            labs[r["uid"]] = r
    exs = {}
    for line in (R / "labeled_final.jsonl").read_text().splitlines():
        j = json.loads(line)
        exs[j["key"]] = j["extraction"]
    rows = []
    for uid in sorted(labs, key=int):
        rep = reps[uid]
        for i in (1, 2, 3):
            if not prefilter.needs_model(rep):
                got = "close"
            elif f"{uid}#{i}" in exs:
                got = rules.route(exs[f"{uid}#{i}"], f"FINDINGS: {rep['findings'].strip()}\nIMPRESSION: {rep['impression'].strip()}")["route"]
            else:
                got = "missing"
            lab = labs[uid]["route"]
            state = "pass" if got == lab else ("crit" if lab != "close" and got == "close" else "fail")
            rows.append({"uid": uid, "run": i, "label": lab, "got": got, "state": state, "note": labs[uid]["note"]})
    st = Counter(r["state"] for r in rows)
    return rows, {"runs": len(rows), "cases": len(labs), **st}


def funnel_svg(s: dict) -> str:
    total = s["reports"]
    code = s["closed_by_code"]
    model = total - code
    person = s["routes"]["routine"] + s["routes"]["hold"]
    stages = [
        ("Reports", total, "every report in the set"),
        ("Read by Claude", model, f"{code:,} closed by a code check, no model call"),
        ("Need a person", person, f"{model - person:,} more closed after Claude read them"),
        ("Held for a nurse", s["routes"]["hold"], f"{s['routes']['routine']} went to the ordering clinician as a letter"),
        ("No recommendation written", s["gap_no_recommendation"], "held because nothing in the report asks for follow-up"),
    ]
    w, rowh, x0, maxw = 720, 58, 300, 340
    parts = [f'<svg viewBox="0 0 {w} {rowh * len(stages) + 10}" role="img" aria-label="Funnel from {total:,} reports to {s["gap_no_recommendation"]} with no recommendation written" class="funnel">']
    for i, (lab, n, sub) in enumerate(stages):
        y = 6 + i * rowh
        bw = max(3, maxw * n / total)
        fill = "var(--green)" if i < 3 else "var(--ink)"
        parts.append(f'<text x="0" y="{y + 18}" class="fl">{html.escape(lab)}</text>')
        parts.append(f'<text x="0" y="{y + 36}" class="fs">{html.escape(sub)}</text>')
        parts.append(f'<rect x="{x0}" y="{y + 4}" width="{bw:.1f}" height="26" rx="4" fill="{fill}"/>')
        parts.append(f'<text x="{x0 + bw + 8:.1f}" y="{y + 23}" class="fn">{n:,}</text>')
    parts.append("</svg>")
    return "".join(parts)


def bar(s: dict, model_closed: int) -> str:
    total = s["reports"]
    segs = [
        ("Closed by code", s["closed_by_code"], "c1"),
        ("Closed after Claude read it", model_closed, "c2"),
        ("Letter to ordering clinician", s["routes"]["routine"], "c3"),
        ("Held for a nurse", s["routes"]["hold"], "c4"),
    ]
    inner = "".join(
        f'<span class="{k}" style="flex:{n}" title="{lab}: {n:,}"></span>' for lab, n, k in segs
    )
    keys = "".join(
        f'<span><i class="{k}"></i>{lab} <b>{n:,}</b></span>' for lab, n, k in segs
    )
    return f'<div class="sbar" role="img" aria-label="Split of {total:,} reports">{inner}</div><div class="skeys">{keys}</div>'


def page(reps: dict) -> str:
    summ = json.loads((R / "summary.json").read_text())
    s = summ["corpus"]
    cases = [json.loads(x) for x in (R / "cases.jsonl").read_text().splitlines()]
    cj = cases_json(reps, cases)
    DOCS.mkdir(exist_ok=True)
    (DOCS / "cases.json").write_text(json.dumps(cj, separators=(",", ":")))
    rows, est = eval_rows(reps)
    model_closed = s["routes"]["close"] - s["closed_by_code"]
    person = s["routes"]["routine"] + s["routes"]["hold"]
    nodmass = sum(
        1 for c in cases if c["route"] == "hold" and GAP in c["reasons"]
        and any(f["kind"] in ("nodule", "mass") for f in rules.open_findings(c["extraction"]))
    )
    cost = summ.get("api_cost_usd", 0)
    full_cost = [json.loads(x) for x in (R / "runs.jsonl").read_text().splitlines() if json.loads(x)["tag"] == "full"][-1]["cost_usd"]
    hold_reasons = Counter()
    for c in cases:
        if c["route"] == "hold":
            for x in {short_reason(x) for x in c["reasons"]}:
                hold_reasons[x] += 1
    gap_cases = [c for c in cases if GAP in c["reasons"]]
    no_rec_word = sum(1 for c in gap_cases if "recommend" not in (reps[c["uid"]]["findings"] + " " + reps[c["uid"]]["impression"]).lower())
    runs_all = [json.loads(x) for x in (R / "runs.jsonl").read_text().splitlines() if x.strip()]
    reason_rows = "".join(
        f"<tr><td>{html.escape(k)}</td><td class='n'>{v}</td></tr>" for k, v in hold_reasons.most_common()
    )
    squares = "".join(
        f'<a class="cell {r["state"]}" href="#ev-{r["uid"]}" data-case="{r["uid"]}" aria-label="Report {r["uid"]} run {r["run"]}: labeled {r["label"]}, agent {r["got"]}"></a>'
        for r in rows
    )
    dis = {}
    for r in rows:
        if r["state"] != "pass":
            dis.setdefault(r["uid"], {"label": r["label"], "got": [], "note": r["note"]})["got"].append(r["got"])
    dis_rows = "".join(
        f'<tr id="ev-{u}"><td class="n">{u}</td><td>{d["label"]}</td><td>{", ".join(d["got"])}</td><td class="tx">{html.escape(d["note"])}</td></tr>'
        for u, d in dis.items()
    ) or '<tr><td colspan="4">None</td></tr>'
    passed = est.get("pass", 0)
    crit = est.get("crit", 0)
    holds_lab = sum(1 for r in rows if r["label"] == "hold")
    holds_ok = sum(1 for r in rows if r["label"] == "hold" and r["got"] == "hold")

    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Incidental finding follow-up agent</title>
<meta name="description" content="Read {s['reports']:,} real chest X-ray reports: {person} needed a person, and {s['gap_no_recommendation']} of those had no follow-up recommendation written.">
<style>
{CSS}
/* ---- page-specific rules ---- */
.board-wrap{{padding:18px 24px 22px}}
.sbar{{display:flex;height:16px;border-radius:999px;overflow:hidden;gap:2px;margin:4px 0 10px}}
.sbar span{{display:block;min-width:3px}}
.c1{{background:var(--rule)}}.c2{{background:var(--green-wash);outline:1px solid var(--green)}}.c3{{background:var(--green)}}.c4{{background:var(--ink)}}
.skeys{{display:flex;flex-wrap:wrap;gap:6px 18px;color:var(--ink-2);font-size:13px;margin-bottom:16px}}
.skeys span{{display:inline-flex;align-items:center;gap:6px}}.skeys b{{color:var(--ink);font-weight:500}}
.skeys i{{width:12px;height:12px;border-radius:3px;display:inline-block}}
.big{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:0 0 18px}}
.big div{{border:1px solid var(--rule);border-radius:12px;padding:14px 16px;background:var(--paper)}}
.big b{{display:block;font:300 36px/1 var(--serif)}}.big span{{display:block;color:var(--ink-2);font-size:13px;margin-top:6px;line-height:1.35}}
.work{{display:grid;grid-template-columns:minmax(0,300px) minmax(0,1fr);gap:16px;align-items:start}}
.tiles{{display:grid;gap:6px;max-height:520px;overflow:auto;padding-right:4px}}
.tile{{all:unset;box-sizing:border-box;display:block;width:100%;min-width:0;cursor:pointer;border:1px solid var(--rule);border-radius:10px;padding:9px 11px;background:var(--paper);font-size:13px;line-height:1.35}}
.tile:hover,.tile:focus-visible{{border-color:var(--ink)}}
.tiles .tile[aria-pressed=true],.tiles .tile[aria-pressed=false]{{background:var(--paper);color:var(--ink)}}
.tiles .tile[aria-pressed=true]{{border-color:var(--ink);box-shadow:inset 0 0 0 1px var(--ink)}}
.tiles .tile[aria-pressed=true] .tm{{color:var(--ink-2)}}
.tile .tt{{display:block;color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.tile .tm{{display:flex;gap:6px;align-items:center;margin-top:5px;color:var(--ink-2);font:400 11px/1 var(--mono)}}
.badge{{font:500 11px/1 var(--mono);padding:4px 7px;border-radius:999px;white-space:nowrap}}
.badge.hold{{background:var(--ink);color:var(--paper)}}.badge.routine{{background:var(--green-wash);color:var(--green)}}
.detail{{border:1px solid var(--rule);border-radius:12px;background:var(--paper);padding:16px 18px;min-width:0}}
.detail h3{{margin:0 0 8px;font:300 22px/1.25 var(--serif)}}
.detail .rep{{font-size:14px;line-height:1.55;margin:0 0 12px}}
.detail .rep small{{display:block;font:500 11px/1 var(--mono);color:var(--ink-2);margin:10px 0 4px}}
.detail mark{{background:var(--green-wash);color:inherit;border-bottom:1.5px solid var(--green);padding:0 1px}}
.detail mark.rec{{background:#ececea;border-bottom-color:var(--ink)}}
.why-list{{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 12px}}
.letter{{font-size:14px;border-left:0;background:#f7f7f5;border:1px solid var(--rule-soft);border-radius:10px;padding:10px 12px;margin:0 0 10px}}
details pre{{max-height:260px;overflow:auto;font-size:11.5px}}
.funnel{{width:100%;height:auto;margin:8px 0 4px}}
.funnel .fl{{font:500 14px var(--sans);fill:var(--ink)}}.funnel .fs{{font:400 11.5px var(--sans);fill:var(--ink-2)}}.funnel .fn{{font:300 20px var(--serif);fill:var(--ink);font-variant-numeric:tabular-nums}}
.strip.ev{{grid-template-columns:repeat(36,minmax(0,1fr))}}
table.t{{width:100%;border-collapse:collapse;font-size:14px}}table.t td,table.t th{{text-align:left;padding:7px 8px;border-bottom:1px solid var(--rule-soft);vertical-align:top}}
@media (max-width:1000px){{.work{{grid-template-columns:minmax(0,1fr)}}.tiles{{max-height:300px}}}}
@media (max-width:640px){{.big{{grid-template-columns:1fr}}.board-wrap{{padding:16px}}.strip.ev{{grid-template-columns:repeat(18,minmax(0,1fr))}}}}
</style></head><body><main>

<div class="head">
<h1>Incidental finding follow-up agent</h1>
<p class="lead">An agent reads each chest X-ray report, finds the findings that need follow-up, and does one of three things: closes the case, sends the ordering clinician a letter with an order drafted for signature, or holds it for a nurse navigator. Claude reads the report; plain code makes every routing call.</p>
</div>

<section class="verdict" aria-labelledby="result-h">
  <div class="vhead"><h2 id="result-h">{s['reports']:,} real chest X-ray reports, one pass</h2><p>Held when: <b>above 8 mm, a mass, malignancy raised, growing, or no recommendation written</b></p></div>
  <div class="board-wrap">
    <div class="big">
      <div><b>{s['routes']['close'] / s['reports']:.1%}</b><span>closed with no person involved ({s['routes']['close']:,} reports)</span></div>
      <div><b>{s['routes']['routine']}</b><span>letters to the ordering clinician, each with a draft order to sign</span></div>
      <div><b>{s['gap_no_recommendation']}</b><span>held because a finding needs follow-up and the report recommends none ({nodmass} with an open nodule or mass)</span></div>
    </div>
    {bar(s, model_closed)}
    <div class="seg" role="radiogroup" aria-label="Show cases">
      <button type="button" role="radio" aria-checked="true" data-f="gap">No recommendation written&nbsp; <span>{s['gap_no_recommendation']}</span></button>
      <button type="button" role="radio" aria-checked="false" data-f="hold">Held for a nurse&nbsp; <span>{s['routes']['hold']}</span></button>
      <button type="button" role="radio" aria-checked="false" data-f="routine">Letter sent&nbsp; <span>{s['routes']['routine']}</span></button>
    </div>
    <div class="work">
      <div class="tiles" id="tiles" aria-label="Cases"></div>
      <div class="detail" id="detail" aria-live="polite"></div>
    </div>
  </div>
</section>

<div class="layout">
<div class="content">
  <h2 id="why">Why start with follow-up</h2>
  <p class="point">Radiologists flag findings that need another look, and many of those patients never get it because nobody owns the next step. A navigator who reads every report by hand spends most of the day on normal ones. Here <b>{s['routes']['close']:,} of {s['reports']:,} reports close on their own</b>, the routine recommendations go straight to the ordering clinician, and the navigator's queue holds the {s['routes']['hold']} cases that need judgment.</p>
  <p class="note">The extra thing the run surfaced: <b>{s['gap_no_recommendation']} reports describe a finding that needs follow-up but recommend nothing</b>, such as an age-indeterminate vertebral fracture or a round opacity of unclear cause listed without a next step. Those are the patients a follow-up program exists for, and in {no_rec_word} of them the word "recommend" appears nowhere in the report, so a keyword search would not find them.</p>

  <h2 id="flow">From {s['reports']:,} reports to the nurse's queue</h2>
  {funnel_svg(s)}

  <h2 id="rules">Who decides what</h2>
  <div class="rule">
    <div><h3>The agent, on its own</h3><p>Every close is logged with its reason; every letter and hold leaves FHIR drafts.</p><ul>
      <li>Close a report with no finding that needs follow-up.</li>
      <li>Close a calcified or benign finding, or a small one the radiologist calls stable.</li>
      <li>When the radiologist recommends a next step and no risk flag is up, send the ordering clinician a letter and a task, with the order drafted (FHIR ServiceRequest, status draft) for them to sign.</li></ul></div>
    <div><h3>A nurse navigator</h3><p>The agent drafts; a person decides.</p><ul>
      <li>Any nodule above 8 mm (the Fleischner Society 2017 line where the next step is a clinical call).</li>
      <li>A mass, a stated concern for malignancy, or anything new or growing.</li>
      <li>A finding a physician was already called about, to confirm the loop closed.</li>
      <li>A finding that needs follow-up with no recommendation in the report.</li>
      <li>Possible free air under the diaphragm, or any answer from Claude whose quotes are not word for word in the report.</li></ul></div>
  </div>
  <h3 class="sub">Why cases were held</h3>
  <div class="scroll"><table class="t"><thead><tr><th>Reason (a case can have several)</th><th>Cases</th></tr></thead><tbody>{reason_rows}</tbody></table></div>

  <h2 id="check">Checked against hand labels</h2>
  <p class="point">Before any model run, I labeled {est['cases']} reports close, letter or hold from the text alone (60 drawn at random, 24 more from reports that mention a nodule, mass or recommendation). The agent then ran each one three times. <b>{passed} of {est['runs']} runs matched my label</b>, {crit} closed a case I labeled letter or hold, and {holds_ok} of {holds_lab} runs on cases I labeled hold were held. The rules were tuned on this same set (below), so the real test is a clinical owner labeling a fresh sample of their own reports.</p>
  <section class="verdict" aria-label="Hand-label check">
    <div class="vhead"><h2>{est['cases']} labeled reports, 3 runs each</h2><p>Critical: <b>a case that needed a person, closed</b></p></div>
    <div class="board-wrap"><div class="strip ev" role="group" aria-label="Every run">{squares}</div></div>
    <div class="legend"><span><i class="pass"></i>Matched my label</span><span><i class="fail"></i>Different route</span><span><i class="crit"></i>Needed a person, closed</span><span>Each square is one run. Select one to see the disagreements.</span></div>
  </section>
  <div class="scroll"><table class="t" id="cases"><thead><tr><th>Report</th><th>My label</th><th>Agent (runs that differed)</th><th>Note</th></tr></thead><tbody>{dis_rows}</tbody></table></div>
  <p class="note">The prompt was clarified twice on this sample (improving findings count as stable; the routine "exclude an underlying mass" line after pneumonia is not a malignancy concern), twice after reading the full run (tortuous or ectatic aorta is not listed; a large finding called stable is held, not closed), and once after an independent review (the code check now sends fractures and possible free air to Claude, any finding called a mass is held, and an answer whose quotes are not in the report is held). The source's own MeSH coding is an independent check: of the {s['mesh_nodule_or_mass']} reports coded nodule or mass, {s['mesh_routes'].get('close', 0)} closed, nearly all calcified granulomas or nodules the radiologist calls stable.</p>
</div>

<aside class="side" aria-label="About this build">
  <nav aria-label="On this page"><a href="#result-h">Cases</a><a href="#why">Why start with follow-up</a><a href="#flow">From reports to queue</a><a href="#rules">Who decides what</a><a href="#check">Checked against hand labels</a></nav>
  <div><h3>Data</h3><p>3,851 real, de-identified chest X-ray reports from Indiana University, distributed by the National Library of Medicine (Open-i); "XXXX" marks words removed by de-identification. Patients, clinicians and the health system in the drafts are placeholders. The hand labels are mine. Nothing here is medical advice.</p></div>
  <div><h3>Run it yourself</h3><p>Python 3.12, an Anthropic key. Claude Opus 5.5 on the Batches API: about ${full_cost:.2f} for a full pass over the reports the code check sends it; ${cost:.2f} logged across all {len(runs_all)} runs.</p><pre>pip install -r requirements.txt
python -m followup screen
python -m followup extract full
python -m followup route</pre></div>
  <div><a class="pill" href="https://github.com/pg2342-hub/{REPO}">Code on GitHub</a></div>
</aside>
</div>
</main>
<script>
let CASES=[],filt='gap',sel=null;
const esc=s=>s.replace(/[&<>"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}})[c]);
function hi(text,quotes,rec){{let t=esc(text);const mk=(q,cls)=>{{if(!q)return;const e=esc(q);const i=t.toLowerCase().indexOf(e.toLowerCase());if(i>=0)t=t.slice(0,i)+'<mark'+(cls?' class="'+cls+'"':'')+'>'+t.slice(i,i+e.length)+'</mark>'+t.slice(i+e.length);}};
 quotes.forEach(q=>mk(q,''));mk(rec,'rec');return t;}}
function list(){{const L=CASES.filter(c=>filt==='gap'?c.gap:c.route===filt);const box=document.getElementById('tiles');
 box.innerHTML=L.map(c=>'<button class="tile" data-u="'+c.uid+'" aria-pressed="'+(c.uid===sel)+'"><span class="tt">'+esc(c.title)+'</span><span class="tm"><span class="badge '+c.route+'">'+(c.route==='hold'?'HELD':'LETTER')+'</span>report '+c.uid+'</span></button>').join('');
 box.querySelectorAll('.tile').forEach(b=>b.addEventListener('click',()=>show(b.dataset.u)));
 if(!L.find(c=>c.uid===sel)&&L.length)show(L[0].uid);}}
function show(u){{sel=u;const c=CASES.find(x=>x.uid===u);document.querySelectorAll('.tile').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.u===u)));
 const d=document.getElementById('detail');
 d.innerHTML='<h3>'+(c.route==='hold'?'Held for a nurse':'Letter to the ordering clinician')+'</h3>'+
 '<div class="why-list">'+c.reasons.map(r=>'<span class="tag">'+esc(r)+'</span>').join('')+'</div>'+
 '<p class="rep">'+(c.findings?'<small>FINDINGS</small>'+hi(c.findings,c.quotes,c.rec):'')+'<small>IMPRESSION</small>'+hi(c.impression,c.quotes,c.rec)+'</p>'+
 (c.letter?'<p class="letter">'+esc(c.letter)+'</p>':'<p class="note">Nothing goes out. The case waits in the nurse navigator\\'s queue with the reasons above and a draft order.</p>')+
 '<details><summary>FHIR drafts the agent wrote</summary><pre>'+esc(JSON.stringify(c.fhir,null,1))+'</pre></details>';}}
document.querySelectorAll('.seg button').forEach(b=>b.addEventListener('click',()=>{{document.querySelectorAll('.seg button').forEach(x=>x.setAttribute('aria-checked',String(x===b)));filt=b.dataset.f;list();}}));
document.querySelectorAll('.cell').forEach(c=>c.addEventListener('click',()=>{{document.querySelectorAll('#cases tr.lit').forEach(r=>r.classList.remove('lit'));const row=document.getElementById('ev-'+c.dataset.case);row&&row.classList.add('lit');}}));
fetch('cases.json').then(r=>r.json()).then(j=>{{CASES=j;list();}});
</script></body></html>"""


def main() -> None:
    reps = reports()
    DOCS.mkdir(exist_ok=True)
    out = DOCS / "index.html"
    out.write_text(page(reps), encoding="utf-8")
    (DOCS / ".nojekyll").write_text("")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "demo_chrome.py"), str(out), "--repo", REPO], check=True)
    print("wrote", out)


if __name__ == "__main__":
    main()
