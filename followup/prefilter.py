"""Code-only first pass. A report reaches the model only if its text could hold a
finding that needs follow-up. Everything else closes here with no model call.

The terms are wide on purpose: a miss here is a missed follow-up, so the cost of a
false alarm (one cheap model call) is much lower than the cost of a miss."""
import re

TERMS = re.compile(
    r"nodul|mass|lesion|opacit|densit|recommend|consider|follow|further evaluation|"
    r"\bct\b|computed tomograph|cross[- ]sectional|aneurysm|ectasi|dilat|tortuous aort|"
    r"adenopathy|lymph|hil(ar|um)|mediastinal widening|widen|"
    r"suspicious|neoplas|tumou?r|malignan|carcinoma|cancer|metasta|cavit|spicul|"
    r"granulom|lytic|sclerotic|blastic|expansile|cyst|correlat|comparison|prior (study|exam|film)|"
    r"fractur|deformit|wedg|compression|lucen|free air|free intraperitoneal|pneumoperitoneum|subphrenic|subdiaphragmatic",
    re.I,
)


def text(r: dict) -> str:
    return f"{r.get('findings', '')} {r.get('impression', '')}".strip()


def needs_model(r: dict) -> bool:
    return bool(TERMS.search(text(r)))
