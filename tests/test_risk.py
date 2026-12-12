"""Quality rubric and risk register tests. 'Now' is frozen at Sunday 8 Nov 2026, 12:00 London."""

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.project import Project
from app.quality import score_risk
from app.risk import RiskService, normalise_risk_id
from app.tools import ToolExecutor

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 8, 12, 0, tzinfo=ZoneInfo("Europe/London"))
TODAY = NOW.date()
PROJECT = Project.load(ROOT / "data" / "project.json")

GOOD = dict(
    title="Gas main clash at Eastgate station footbridge",
    cause="Gas main records near the footbridge base are over 30 years old",
    event="Excavation for the footbridge foundation hits an uncharted gas main",
    effect="Works stop for 3 weeks while the gas main is diverted, costing about £75k",
    package="Stations", category="utilities", owner="Emma",
    likelihood=3, cost_impact=3, time_impact=3, proximity_date="2027-01-15",
    mitigations=[{"action": "Commission a ground penetrating radar survey", "owner": "Jack Robinson",
                  "due_date": "2026-12-01"}],
)


@pytest.fixture
def svc(tmp_path):
    return RiskService(tmp_path / "r.db", PROJECT, seed_dir=ROOT / "data", now_fn=lambda: NOW)


@pytest.fixture
def empty(tmp_path):
    return RiskService(tmp_path / "e.db", PROJECT, seed_dir=None, now_fn=lambda: NOW)


# -- rubric ---------------------------------------------------------------------

def test_good_risk_scores_full_marks():
    q = score_risk(GOOD | {"package": "STN", "category": "Utilities", "owner": "Emma Clarke"},
                   PROJECT, today=TODAY)
    assert q["quality_score"] == 100 and q["quality_grade"] == "Good" and not q["missing"]


def test_poor_risk_lists_follow_up_questions():
    q = score_risk({"event": "Lack of resources", "effect": "Delays", "owner": "TBC"}, PROJECT, today=TODAY)
    assert q["quality_grade"] == "Poor"
    ids = {c["id"] for c in q["checks"] if not c["passed"]}
    assert {"cause", "event", "effect", "specific_effect", "owner", "assessed", "proximity", "mitigation"} <= ids
    assert any("cause" in w for w in q["warnings"])           # "Lack of..." reads like a cause
    assert any(t.startswith("Ask") for t in q["missing"])


def test_partial_mitigation_gets_partial_points():
    q = score_risk(GOOD | {"mitigations": [{"action": "Survey the area first", "owner": "", "due_date": None}]},
                   PROJECT, today=TODAY)
    mit = next(c for c in q["checks"] if c["id"] == "mitigation")
    assert mit["points"] == 7 and "who will do" in mit["tip"]


def test_overdue_warning_uses_the_service_clock_not_the_wall_clock():
    """The rubric and the register must agree about what is overdue.

    GOOD's mitigation is due 2026-12-01. With "now" frozen at 2026-11-08 that is 23 days away,
    so there must be no past-due warning -- even when the machine running the tests thinks
    otherwise. Before the clock was threaded through, this warned from 2026-12-02 onwards and
    the rubric silently disagreed with RiskService.now.
    """
    q = score_risk(GOOD, PROJECT, today=TODAY)
    assert not any("due date in the past" in w for w in q["warnings"])

    # Same risk, a clock a month later: now it genuinely is overdue.
    q_later = score_risk(GOOD, PROJECT, today=date(2026, 12, 12))
    assert any("due date in the past" in w for w in q_later["warnings"])


def test_rubric_will_not_silently_fall_back_to_the_wall_clock():
    """today is keyword-only and required, so the bug cannot come back by omission."""
    with pytest.raises(TypeError):
        score_risk(GOOD, PROJECT)


def test_service_scores_overdue_mitigations_against_its_own_now(empty):
    """End to end: a risk saved through the service inherits the frozen clock, not date.today()."""
    created = empty.create_risk(
        raised_by="Liam Walsh", package="OLE",
        event="OLE foundation piling strikes an uncharted signalling cable",
        cause="Utility records along the cess are incomplete",
        effect="Piling stops for 2 weeks and foundations are redesigned, about 60 thousand pounds",
        mitigations=[{"action": "Ground penetrating radar survey at each foundation",
                      "owner": "Jack Robinson", "due_date": "2026-12-01"}])
    assert created["ok"], created
    check = empty.check_risk_quality(
        event="OLE foundation piling strikes an uncharted signalling cable",
        mitigations=[{"action": "Ground penetrating radar survey at each foundation",
                      "owner": "Jack Robinson", "due_date": "2026-12-01"}])
    assert not any("due date in the past" in w for w in check["warnings"])


def test_quantified_fields_count_as_specific():
    q = score_risk(GOOD | {"effect": "Programme slips", "delay_weeks": 4}, PROJECT, today=TODAY)
    assert next(c for c in q["checks"] if c["id"] == "specific_effect")["passed"]


# -- reference data ------------------------------------------------------------------

@pytest.mark.parametrize("raw,code", [("CIV", "CIV"), ("civils", "CIV"), ("Signalling", "SIG"),
                                      ("electrification", "OLE"), ("possessions", "ACC"), ("drainage", "DRN")])
def test_package_resolution(raw, code):
    assert PROJECT.resolve_package(raw) == code


def test_person_and_id_resolution():
    assert PROJECT.resolve_person("Emma") == "Emma Clarke"
    assert PROJECT.resolve_person("okafor") == "Grace Okafor"
    assert PROJECT.resolve_person("Dave Smith") == "Dave Smith"
    assert normalise_risk_id("risk 49") == normalise_risk_id("r0049") == "R-0049"


# -- register --------------------------------------------------------------------

def test_seed_loads_with_mixed_quality(svc):
    k = svc.kpis()
    assert k["open_risks"] >= 40
    assert k["poor_quality_risks"] > 0 and k["pct_good_quality"] < 100
    assert k["overdue_actions"] > 0 and k["risks_without_mitigation"] > 0
    assert k["red_risks"] + k["amber_risks"] + k["green_risks"] + k["unscored_risks"] == k["open_risks"]


def test_search_finds_existing_risk_with_site_words(svc):
    # Seed has "Gas main diversion delayed at ..." and "Utility strike during excavation at ..."
    r = svc.search_risks("we might hit a gas pipe when digging", package="Utilities")
    assert r["ok"] and r["count"] >= 1
    assert any("utility" in m["shared_keywords"] for m in r["matches"])


def test_check_quality_draft_does_not_save(svc):
    before = svc.kpis()["open_risks"]
    r = svc.check_risk_quality(**GOOD)
    assert r["ok"] and r["quality_score"] == 100 and r["rating"] == "Amber" and r["risk_score"] == 9
    assert r["summary"].startswith("Because gas main records")
    assert r["draft"]["owner"] == "Emma Clarke" and r["draft"]["package"] == "STN"
    assert svc.kpis()["open_risks"] == before


def test_create_update_and_mitigate(empty):
    created = empty.create_risk(raised_by="Kwame", **GOOD)
    assert created["ok"], created
    risk = created["risk"]
    assert risk["risk_id"] == "R-0001" and risk["risk_id_spoken"] == "R 1"
    assert risk["quality_score"] == 100 and risk["source"] == "voice" and risk["raised_by"] == "Kwame Mensah"
    assert len(risk["mitigations"]) == 1

    upd = empty.update_risk("1", changed_by="Emma", likelihood=5, note="Survey found more pipes")
    assert upd["ok"] and upd["changed"] == ["likelihood"]
    assert upd["risk"]["rating"] == "Red" and upd["risk"]["risk_score"] == 15
    assert upd["risk"]["history"][0]["field"] == "likelihood"
    assert upd["risk"]["history"][0]["changed_by"] == "Emma Clarke"

    add = empty.add_mitigation("R-0001", "Agree a diversion date with the gas network", "Jack", "2026-12-20")
    assert add["ok"] and add["action_id"] == "A-0002" and add["owner"] == "Jack Robinson"
    assert empty.add_mitigation("R-0001", "Too late action here", "Jack", "2026-01-01")["error"] == "due_in_past"


def test_poor_capture_still_saves_and_flags_gaps(empty):
    r = empty.create_risk(raised_by="Tom Reid", event="Crane lift might be cancelled", package="CIV")
    assert r["ok"] and r["risk"]["quality_grade"] == "Poor" and r["still_missing"]


def test_validation_errors(empty):
    assert empty.create_risk(raised_by="Tom", event="Something could go wrong here", package="Space")["error"] == \
        "unknown_package"
    assert empty.check_risk_quality(likelihood=9)["error"] == "invalid_score"
    assert empty.get_risk("R-0999")["error"] == "not_found"
    assert empty.update_risk("R-0001", changed_by="x", status="Maybe")["error"] in ("invalid_status", "not_found")


def test_early_warning_suggestion(empty):
    soon = GOOD | {"proximity_date": "2026-11-20", "time_impact": 4}
    assert empty.check_risk_quality(**soon)["early_warning_suggested"] is True
    assert empty.check_risk_quality(**GOOD)["early_warning_suggested"] is False


def test_exports_for_power_bi(svc):
    risks = svc.export_rows("risks")
    assert {"risk_id", "package_name", "quality_score", "expected_cost_gbp", "rating"} <= set(risks[0])
    mits = svc.export_rows("mitigations")
    assert any(m["is_overdue"] for m in mits)
    assert svc.kpis()["expected_cost_gbp"] > 0


def test_tool_executor(svc):
    run = ToolExecutor(svc)
    assert run("search_risks", {"query": "steel gantry fabrication", "junk": 1})["ok"]
    assert run("nope", {})["error"] == "unknown_tool"
    assert run("create_risk", {"event": "x"})["error"] == "bad_arguments"


# -- provider selection ----------------------------------------------------------

def test_livekit_is_chosen_automatically_when_a_cloned_voice_is_configured(monkeypatch):
    """You only set LIVEKIT_VOICE_ID on purpose, so it should win over OpenAI TTS."""
    from app.config import load_settings

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.delenv("TTS_PROVIDER", raising=False)
    monkeypatch.setenv("LIVEKIT_API_KEY", "lk-key")
    monkeypatch.setenv("LIVEKIT_API_SECRET", "lk-secret")
    monkeypatch.setenv("LIVEKIT_VOICE_ID", "v_abc123")

    s = load_settings()
    assert s.tts_provider == "livekit"
    assert s.livekit_voice_id == "v_abc123"
    assert s.stt_provider == "openai", "speech-to-text should still use OpenAI"

    monkeypatch.delenv("LIVEKIT_VOICE_ID")
    assert load_settings().tts_provider == "openai", "no voice id, no reason to use LiveKit"


def test_health_warns_when_livekit_is_half_configured(monkeypatch):
    from app.config import load_settings
    from app.main import _check_keys

    monkeypatch.setenv("TTS_PROVIDER", "livekit")
    monkeypatch.setenv("LIVEKIT_API_KEY", "lk-key")
    monkeypatch.delenv("LIVEKIT_API_SECRET", raising=False)
    monkeypatch.delenv("LIVEKIT_VOICE_ID", raising=False)

    problems = " ".join(_check_keys(load_settings()))
    assert "LIVEKIT_API_SECRET" in problems
    assert "LIVEKIT_VOICE_ID" in problems
