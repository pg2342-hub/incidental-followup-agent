"""Claude reads one report and returns facts, with verbatim quotes. It does not route.

Routing is plain code (followup/rules.py), so a clinician can read every rule, and
every quote is checked against the report text before it is used."""
import json
import time
from pathlib import Path

MODEL = "claude-opus-5-5"

SYSTEM = """You read one chest radiograph report and pull out the facts a follow-up program needs. You do not decide what happens next; code does that from your answer.

The reports are de-identified: some words were replaced with XXXX. Never guess what XXXX hides. If a size's unit is hidden (for example "10 XXXX nodule"), give size_mm only when the number plus context makes the unit clear (a nodule "10 XXXX" is 10 mm; "1.4 cm" is 14 mm); otherwise null.

findings: list each finding that could need follow-up imaging or tracking. That means pulmonary nodules, masses, round or indeterminate opacities, mediastinal or hilar prominence or adenopathy, aortic aneurysm (only when the report says aneurysm, gives a diameter, or raises a concern such as dissection; do not list tortuosity, ectasia, unfolding or atherosclerotic calcification), bone lesions or fractures of unknown cause, and possible free air under the diaphragm. Also list any other finding the radiologist attaches a follow-up recommendation to. Do NOT list routine acute findings (pneumonia, infiltrate, atelectasis, effusion, edema, cardiomegaly, lines and tubes) unless the radiologist recommends follow-up for them. Do not list things the report says are absent ("no nodules").
For each finding:
- quote: the shortest exact span from the report that names it, copied character for character.
- kind: nodule | mass | indeterminate_opacity | mediastinal_or_hilar | aortic | bone | urgent | other. Use urgent for findings that need same-day attention and are easy to lose in a routine queue: possible free air under the diaphragm (pneumoperitoneum), or a new large pneumothorax. Use mass whenever the radiologist uses the word mass for it, including "mass not excluded".
- size_mm: number or null.
- benign: true only when the report says definitively that it is calcified, a granuloma, or another benign cause. Hedged words ("may be", "possibly", "presumably", "favored") are false, except that "presumably granuloma" with stated stability still counts as stable below.
- stable_or_known: true when the report calls it stable, unchanged, chronic, known, previously characterized, decreased, improving, resolving, or no longer seen.
- growing: true when the report says it is new compared with a prior, increased, enlarging, or worsening.
- malignancy_concern: true when the radiologist raises cancer, malignancy, metastasis or neoplasm as a possibility for it (not when the report rules it out). The routine phrase in a post-pneumonia follow-up ("to ensure resolution and exclude an underlying mass") is not a concern by itself.

recommendation: the radiologist's recommendation for a further test or follow-up exam.
- present: true for any recommended or suggested further imaging, repeat or follow-up exam, or comparison with prior studies, including conditional ones ("consider", "may be helpful", "if clinically indicated", "if high risk"). False for "clinical correlation" alone, and false for generic disclaimers that are not about a finding in this report (for example "fractures may not be demonstrated, consider additional imaging as clinically warranted").
- quote: the exact recommendation sentence or clause, or "".
- action: ct_chest | other_imaging | repeat_radiograph | compare_priors | other | none. Use ct_chest when the text says CT, or when the test word is hidden by XXXX but the sentence is about further characterizing a chest finding ("XXXX chest", "noncontrast XXXX"). Use other_imaging for named non-chest imaging.
- conditional: true when the radiologist makes it depend on clinical judgment or risk.
- interval: the stated timing ("2 weeks", "4-6 weeks") or "".

critical_notification: true when the report documents that a physician was notified directly or through a critical result system (for example Primordial or Veriphy), or that the finding was discussed with a named doctor.

Answer with JSON only, matching the schema."""

FINDING = {
    "type": "object",
    "properties": {
        "quote": {"type": "string"},
        "kind": {
            "type": "string",
            "enum": [
                "nodule",
                "mass",
                "indeterminate_opacity",
                "mediastinal_or_hilar",
                "aortic",
                "bone",
                "urgent",
                "other",
            ],
        },
        "size_mm": {"type": ["number", "null"]},
        "benign": {"type": "boolean"},
        "stable_or_known": {"type": "boolean"},
        "growing": {"type": "boolean"},
        "malignancy_concern": {"type": "boolean"},
    },
    "required": [
        "quote",
        "kind",
        "size_mm",
        "benign",
        "stable_or_known",
        "growing",
        "malignancy_concern",
    ],
    "additionalProperties": False,
}

SCHEMA = {
    "type": "object",
    "properties": {
        "findings": {"type": "array", "items": FINDING},
        "recommendation": {
            "type": "object",
            "properties": {
                "present": {"type": "boolean"},
                "quote": {"type": "string"},
                "action": {
                    "type": "string",
                    "enum": [
                        "ct_chest",
                        "other_imaging",
                        "repeat_radiograph",
                        "compare_priors",
                        "other",
                        "none",
                    ],
                },
                "conditional": {"type": "boolean"},
                "interval": {"type": "string"},
            },
            "required": ["present", "quote", "action", "conditional", "interval"],
            "additionalProperties": False,
        },
        "critical_notification": {"type": "boolean"},
    },
    "required": ["findings", "recommendation", "critical_notification"],
    "additionalProperties": False,
}


def report_text(r: dict) -> str:
    return f"FINDINGS: {r.get('findings', '').strip()}\nIMPRESSION: {r.get('impression', '').strip()}"


def params(r: dict) -> dict:
    return {
        "model": MODEL,
        "max_tokens": 3000,
        "output_config": {
            "effort": "low",
            "format": {"type": "json_schema", "schema": SCHEMA},
        },
        "system": [
            {"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}
        ],
        "messages": [{"role": "user", "content": report_text(r)}],
    }


# Batch prices are half of list: Opus 5.5 $2 in / $10 out per million, cache reads $0.10, writes $2.50.
def cost(usage: dict) -> float:
    return (
        usage["input"] * 2
        + usage["cache_read"] * 0.10
        + usage["cache_write"] * 2.5
        + usage["output"] * 10
    ) / 1e6


def run_batch(reports: dict, keys: list, tag: str, runs_log: Path) -> dict:
    """keys are custom ids "<uid>" or "<uid>#<run>"; returns {key: extraction}."""
    import anthropic
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    client = anthropic.Anthropic()
    batch = client.messages.batches.create(
        requests=[
            Request(
                custom_id=k.replace("#", "_r"),
                params=MessageCreateParamsNonStreaming(**params(reports[k.split("#")[0]])),
            )
            for k in keys
        ]
    )
    print("batch", batch.id, len(keys))
    while True:
        b = client.messages.batches.retrieve(batch.id)
        if b.processing_status == "ended":
            break
        print("processing", b.request_counts.processing, flush=True)
        time.sleep(30)
    usage = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0}
    out = {}
    for res in client.messages.batches.results(batch.id):
        k = res.custom_id.replace("_r", "#")
        if res.result.type != "succeeded":
            print("failed", k, res.result.type)
            continue
        msg = res.result.message
        u = msg.usage
        usage["input"] += u.input_tokens
        usage["cache_read"] += u.cache_read_input_tokens or 0
        usage["cache_write"] += u.cache_creation_input_tokens or 0
        usage["output"] += u.output_tokens
        if msg.stop_reason != "end_turn":
            print("stop", k, msg.stop_reason)
            continue
        text = next((blk.text for blk in msg.content if blk.type == "text"), "")
        try:
            out[k] = json.loads(text)
        except json.JSONDecodeError:
            print("bad json", k)
    runs_log.parent.mkdir(parents=True, exist_ok=True)
    with open(runs_log, "a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "tag": tag,
                    "batch": batch.id,
                    "n": len(keys),
                    "ok": len(out),
                    "model": MODEL,
                    "usage": usage,
                    "cost_usd": round(cost(usage), 2),
                }
            )
            + "\n"
        )
    print(f"{tag}: {len(out)}/{len(keys)} ok; usage {usage}; est cost ${cost(usage):.2f}")
    return out
