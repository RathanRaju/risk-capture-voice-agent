"""Risk quality rubric (out of 100).

Deterministic and explainable on purpose: every point maps to a rule you can show in Power BI,
and each failed rule comes with the follow-up question the agent should ask.

| Rule                                       | Points |
|--------------------------------------------|--------|
| Cause stated                               | 15     |
| Risk event stated (and not just a cause)   | 15     |
| Effect stated                              | 15     |
| Effect is specific or quantified           | 10     |
| Named owner (a person, not "TBC"/a team)   | 10     |
| Likelihood and at least one impact scored  | 10     |
| Proximity date                             | 5      |
| Mitigation with action, owner and due date | 15     |
| Package and category                       | 5      |
"""

from __future__ import annotations

import re
from datetime import date

from .project import Project

PLACEHOLDER_OWNERS = {"", "tbc", "tbd", "n a", "na", "none", "unknown", "team", "the team", "contractor",
                      "the contractor", "pm", "package manager", "client", "everyone", "all", "someone"}
VAGUE_ONLY = {"issues", "problems", "delays", "delay", "impact", "impacts", "risk", "risks", "cost", "costs",
              "programme impact", "cost impact", "various", "tbc"}
SPECIFIC_WORDS = re.compile(
    r"(\d|£|week|day|month|shift|possession|milestone|closure|blockade|injur|fatal|harm|budget|overspend|"
    r"handover|commission|entry into service|penalt|fine|prosecution|reputation|disruption|cancel|programme slip|"
    r"critical path|rework|redesign)", re.I)
CAUSE_LIKE_EVENT = re.compile(r"^\s*(lack of|no |not enough|insufficient|inadequate|absence of|failure to)\b", re.I)


def _words(s) -> list[str]:
    return re.findall(r"[A-Za-z0-9£']+", str(s or ""))


def _has_text(s, min_words: int) -> bool:
    w = _words(s)
    return len(w) >= min_words and " ".join(w).lower() not in VAGUE_ONLY


def _named_owner(name, project: Project) -> bool:
    if not name:
        return False
    n = re.sub(r"[^a-z ]", " ", str(name).lower()).strip()
    if n in PLACEHOLDER_OWNERS:
        return False
    return project.is_known_person(name) or len(n.split()) >= 2


def _valid_date(s) -> bool:
    try:
        date.fromisoformat(str(s))
        return True
    except (TypeError, ValueError):
        return False


def _int_1_5(v) -> bool:
    try:
        return 1 <= int(v) <= 5
    except (TypeError, ValueError):
        return False


def score_risk(draft: dict, project: Project, *, today: date) -> dict:
    """Score a risk (draft or saved) against the rubric. Returns score, grade, per-rule results and tips.

    `today` is required rather than defaulting to date.today() on purpose. The register has its own
    clock (RiskService.now, which the tests freeze), and if the rubric read the wall clock instead the
    two would disagree about what is overdue: a mitigation due 2026-12-01 was reported as past due by
    the rubric while the service still saw it as 23 days away. One clock, passed in, no way to forget.
    """
    d = draft or {}
    mitigations = d.get("mitigations") or []
    checks = []

    def add(rule_id, label, max_pts, pts, tip):
        checks.append({"id": rule_id, "label": label, "points": pts, "max": max_pts,
                       "passed": pts == max_pts, "tip": None if pts == max_pts else tip})

    add("cause", "Cause stated", 15, 15 if _has_text(d.get("cause"), 3) else 0,
        "Ask what would cause this to happen (the root cause, not the outcome).")

    event_ok = _has_text(d.get("event"), 4)
    add("event", "Risk event stated", 15, 15 if event_ok else 0,
        "Ask what exactly could happen: the uncertain event itself.")

    add("effect", "Effect stated", 15, 15 if _has_text(d.get("effect"), 3) else 0,
        "Ask what the impact would be if it happened.")

    specific = (_has_text(d.get("effect"), 4) and bool(SPECIFIC_WORDS.search(str(d.get("effect"))))) \
        or bool(d.get("cost_exposure_gbp")) or bool(d.get("delay_weeks"))
    add("specific_effect", "Effect is specific or quantified", 10, 10 if specific else 0,
        "Ask how big the impact could be: roughly how many weeks of delay, or how much cost.")

    add("owner", "Named owner", 10, 10 if _named_owner(d.get("owner"), project) else 0,
        "Ask who should own this risk (a named person, not a team or TBC).")

    scored = _int_1_5(d.get("likelihood")) and (_int_1_5(d.get("cost_impact")) or _int_1_5(d.get("time_impact")))
    add("assessed", "Likelihood and impact scored", 10, 10 if scored else 0,
        "Ask how likely it is on a 1 to 5 scale, and the impact on cost and programme.")

    add("proximity", "Proximity date", 5, 5 if _valid_date(d.get("proximity_date")) else 0,
        "Ask when this could happen (the proximity date).")

    full = [m for m in mitigations if _has_text(m.get("action"), 3) and _named_owner(m.get("owner"), project)
            and _valid_date(m.get("due_date"))]
    partial = [m for m in mitigations if _has_text(m.get("action"), 3)]
    add("mitigation", "Mitigation with owner and due date", 15, 15 if full else (7 if partial else 0),
        "Ask what action would reduce the risk, who will do it and by when." if not partial
        else "Ask who will do the mitigation action and by what date.")

    pkg_ok = bool(project.resolve_package(d.get("package")))
    cat_ok = bool(project.resolve_category(d.get("category")))
    add("classified", "Package and category", 5, 5 if (pkg_ok and cat_ok) else (2 if (pkg_ok or cat_ok) else 0),
        "Confirm the package and pick a category.")

    warnings = []
    if d.get("event") and CAUSE_LIKE_EVENT.search(str(d.get("event"))):
        warnings.append("The event starts like a cause ('lack of...'). Ask what could happen because of it.")
    if d.get("cause") and d.get("event") and str(d["cause"]).strip().lower() == str(d["event"]).strip().lower():
        warnings.append("Cause and event are the same. Separate why it might happen from what might happen.")
    for m in mitigations:
        if _valid_date(m.get("due_date")) and date.fromisoformat(str(m["due_date"])) < today:
            warnings.append(f"Mitigation '{m.get('action', '')[:40]}' has a due date in the past.")

    total = sum(c["points"] for c in checks)
    return {
        "quality_score": total,
        "quality_grade": project.quality_grade(total),
        "checks": checks,
        "missing": [c["tip"] for c in checks if c["tip"]],
        "warnings": warnings,
    }
