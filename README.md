# incidental-followup-agent

An agent that reads chest X-ray reports, finds the findings that need follow-up, and does one of three things: closes the case, sends the ordering clinician a letter and a task with the order drafted for signature, or holds it for a nurse navigator. Claude reads each report and returns facts with word-for-word quotes; plain code (`followup/rules.py`) makes every routing call.

Demo page: https://pranavgudise.dev/incidental-followup-agent/

## Result on 3,851 real reports

- 3,527 closed with no person involved (1,825 by a code check with no model call, the rest after Claude read them)
- 87 letters to the ordering clinician, each with a FHIR ServiceRequest drafted (status draft, intent proposal)
- 237 held for a nurse navigator, 134 of them because a finding needs follow-up and the report recommends none
- Hand-label check: 244 of 252 runs matched (84 reports labeled before any model run, 3 runs each; the rules were then tuned on this set, so it is not an unseen test); none closed a case I labeled letter or hold; every difference was the agent holding a case I would have closed or sent as a letter
- Claude Opus 5.5 on the Batches API: about $2.80 per full pass; $9.34 logged across all runs while building

## How it decides

| Route | When |
|---|---|
| close | no finding needs follow-up; calcified or benign findings; small findings the radiologist calls stable |
| routine | the radiologist recommends a next step and no risk flag is up |
| hold | a nodule above 8 mm (Fleischner Society 2017), anything called a mass, malignancy raised, new or growing, possible free air, a physician already called, a large finding called stable, a finding with no recommendation, or any answer whose quotes are not in the report |

## Run it

```
pip install -r requirements.txt
python -m followup screen          # code filter, no model calls
python -m followup extract full    # Claude batch over the reports the filter passes (needs ANTHROPIC_API_KEY)
python -m followup route           # rules, cases and FHIR drafts
python -m followup score           # hand labels and MeSH check
python scripts/build_demo.py       # demo page
```

The GitHub Action `run the agent` does the same with the repo's key.

## Data

3,851 de-identified chest X-ray reports from the Indiana University collection distributed by the National Library of Medicine's Open-i service (Demner-Fushman et al., J Am Med Inform Assoc 2016), in the widely shared CSV form (`data/indiana_reports.csv`, one row per report with its MeSH codes). "XXXX" marks words removed by de-identification. MeSH codes in the file come from the source and are used only as an independent check. Hand labels in `labels/`. Patients, clinicians and the health system in the drafts are placeholders. Not medical advice.
