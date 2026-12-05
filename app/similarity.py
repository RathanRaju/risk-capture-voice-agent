"""Lightweight duplicate detection: keyword matching with a small construction synonym list.

No ML model needed, and every match is explainable (the shared keywords are returned).
A good next step for a portfolio is swapping this for embeddings and comparing results.
"""

from __future__ import annotations

import re

STOPWORDS = set("""a an and are as at be been being but by can could do does for from had has have if in into is it its
may might more must near not of on onto or our over per should so than that the their them then there these they this
to under up was we were what when where which while who will with within would you your risk there's due also
any some because result resulting lead leading cause caused""".split())

# Canonical term -> words people use for it on site
SYNONYMS = {
    "utility": "utility utilities gas water cable cables services service main mains pipe pipes sewer duct ducts "
               "openreach bt electricity uxo",
    "possession": "possession possessions blockade closure closures isolation isolations access line",
    "weather": "weather rain rainfall flood flooding storm wind winds snow frost ice heat",
    "electrification": "ole overhead electrification wires wire gantry gantries mast masts catenary",
    "consent": "consent consents planning permit permits licence license approval approvals",
    "supply": "supply supplier suppliers delivery deliveries procurement materials lead steel shortage",
    "ground": "ground soil soils geotechnical contamination contaminated asbestos rock voids",
    "signalling": "signalling signal signals interlocking testing commissioning",
    "design": "design designs drawings drawing assurance",
    "stakeholder": "stakeholder stakeholders residents resident council neighbours neighbor neighbours objection complaints",
    "ecology": "ecology bats bat newts newt nesting birds badger badgers habitat environmental",
    "plant": "plant crane cranes rrv excavator machinery breakdown",
    "labour": "labour labor staff resource resources workforce crew crews shortage",
    "structure": "bridge bridges viaduct structure structures culvert culverts embankment cutting retaining wall",
    "track": "track rail rails sleepers ballast points switches",
    "station": "station stations platform platforms canopy footbridge lift lifts",
    "drainage": "drainage drain drains culvert outfall attenuation",
    "excavation": "excavation excavations excavate excavating dig digging trench trenches",
    "withdraw": "cancel cancelled cancelling cancellation withdrawn withdraw withdrawal pulled refused",
    "late": "late delayed delay slip slips slipping overrun overruns",
}
_CANON = {w: canon for canon, words in SYNONYMS.items() for w in words.split()}


def _stem(w: str) -> str:
    for suffix, min_len in (("ing", 6), ("ed", 5), ("es", 5), ("s", 4)):
        if w.endswith(suffix) and len(w) >= min_len:
            return w[: -len(suffix)]
    return w


def tokens(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", str(text or "").lower()):
        if len(w) < 3 or w in STOPWORDS:
            continue
        out.add(_CANON.get(w) or _CANON.get(_stem(w)) or _stem(w))
    return out


def match_score(query_tokens: set[str], risk_tokens: set[str]) -> tuple[float, list[str]]:
    """Share of the query's keywords found in the risk, nudged by overall overlap."""
    if not query_tokens or not risk_tokens:
        return 0.0, []
    shared = query_tokens & risk_tokens
    coverage = len(shared) / len(query_tokens)
    jaccard = len(shared) / len(query_tokens | risk_tokens)
    return round(0.8 * coverage + 0.2 * jaccard, 3), sorted(shared)
