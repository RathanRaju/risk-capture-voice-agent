"""Quality rubric and risk register tests. 'Now' is frozen at Sunday 8 Nov 2026, 12:00 London."""

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.project import Project
from app.quality import score_risk
from app.risk import RiskService, normalise_ew_id, normalise_risk_id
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


def test_risk_score_kpis_agree_with_the_register(svc):
    k = svc.kpis()
    scores = [r["risk_score"] for r in svc.list_risks() if r["risk_score"] is not None]
    assert k["avg_risk_score"] == round(sum(scores) / len(scores), 1)
    assert k["max_risk_score"] == max(scores)
    assert k["avg_risk_rating"] == PROJECT.rating(sum(scores) / len(scores))
    assert k["max_risk_rating"] == PROJECT.rating(max(scores)) == "Red"


def test_risk_score_kpis_on_an_empty_register(empty):
    k = empty.kpis()
    assert k["avg_risk_score"] is None and k["avg_risk_rating"] is None
    assert k["max_risk_score"] is None and k["max_risk_rating"] is None


def test_risk_profile_matrix_matches_each_risks_rating(svc):
    m = svc.risk_profile()
    assert len(m["cells"]) == 25
    assert [c["likelihood"] for c in m["cells"][:5]] == [5] * 5      # highest likelihood on the top row
    for c in m["cells"]:
        assert c["score"] == c["likelihood"] * c["impact"]
        assert c["rating"] == PROJECT.rating(c["score"])
    # Every scored open risk lands in exactly one cell, and the cell's rating is the risk's rating.
    open_rows = svc.list_risks()
    assert m["scored"] + m["unscored"] == len(open_rows)
    by_cell = {}
    for r in open_rows:
        if r["risk_score"] is None:
            continue
        impact = max(i for i in (r["cost_impact"], r["time_impact"]) if i)
        cell = next(c for c in m["cells"] if c["likelihood"] == r["likelihood"] and c["impact"] == impact)
        assert cell["rating"] == r["rating"]
        by_cell[(r["likelihood"], impact)] = by_cell.get((r["likelihood"], impact), 0) + 1
    assert {(c["likelihood"], c["impact"]): c["count"] for c in m["cells"] if c["count"]} == by_cell
    assert m["likelihood_labels"]["5"] == "Very likely"


def test_risk_profile_top_risks_are_the_highest_scores(svc):
    top = svc.risk_profile(top=5)["top_risks"]
    scores = sorted((r["risk_score"] for r in svc.list_risks() if r["risk_score"] is not None), reverse=True)
    assert [t["risk_score"] for t in top] == scores[:5]
    assert top[0]["rating"] == "Red" and all(t["risk_id"].startswith("R-") for t in top)
    closed = top[0]["risk_id"]
    svc.update_risk(closed, changed_by="Samir Patel", status="Closed")
    assert closed not in [t["risk_id"] for t in svc.risk_profile()["top_risks"]]   # open risks only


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


# -- early warning register (NEC4 clause 15) -------------------------------------

MATTER = ("The Carr Brook culvert survey has slipped so the flood design will not be signed off "
          "before the excavation starts")


def test_raise_early_warning_links_to_the_risk_in_both_audit_trails(svc):
    out = svc.raise_early_warning(matter=MATTER, raised_by="Olivia", risk_id="R-0035",
                                  effects=["delay Completion"], meeting_date="2026-11-19")
    assert out["ok"], out
    ew = out["early_warning"]
    assert ew["ew_id"] == "EW-0001"
    assert ew["ew_id_spoken"] == "early warning 1", "IDs are read aloud, so not 'E W 1'"
    assert ew["risk_id"] == "R-0035" and ew["risk_title"]
    assert ew["raised_by"] == "Olivia Turner", "a first name should expand to the full name"
    assert ew["notified_to"] == "Nadia Rahman", "defaults to whoever holds the notify role"
    assert out["notified_to_role"] == "Project Manager"

    # the risk shows the warning, and the register flag follows
    risk = svc.get_risk("R-0035")["risk"]
    assert [e["ew_id"] for e in risk["early_warnings"]] == ["EW-0001"]
    assert risk["early_warning_candidate"] is True
    fields = [h["field"] for h in risk["history"]]
    assert "early_warning_raised" in fields, "the risk's own trail must record it"
    assert "early_warning_candidate" in fields, "and the flag change, per the one-way-in rule"

    # and the warning has its own trail
    assert [h["field"] for h in ew["history"]] == ["raised"]


def test_an_early_warning_does_not_need_a_risk(empty):
    """Clause 15 does not require a register entry first, so risk_id stays optional."""
    ew = empty.raise_early_warning(
        matter="The route operator may cancel the down line access on the 22nd",
        raised_by="Fatima")["early_warning"]
    assert ew["risk_id"] is None and "risk_id_spoken" not in ew
    assert ew["status"] == "Open" and ew["effects"] == []


def test_loose_effect_wording_maps_onto_the_contract_wording(empty):
    ew = empty.raise_early_warning(matter=MATTER, raised_by="Olivia",
                                   effects=["delay completion", "increase the total of the prices"])["early_warning"]
    assert ew["effects"] == ["delay Completion", "increase the total of the Prices"]


def test_an_effect_outside_the_contract_is_refused_with_the_list(empty):
    """The agent must not invent a fifth matter, and needs the real four to retry with."""
    out = empty.raise_early_warning(matter=MATTER, raised_by="Olivia", effects=["costs us money"])
    assert out["error"] == "unknown_ew_effect"
    assert len(out["matters"]) == 4 and "delay Completion" in out["matters"]


@pytest.mark.parametrize("kwargs,code", [
    ({"matter": "survey late", "raised_by": "Olivia"}, "missing_matter"),
    ({"matter": MATTER, "raised_by": ""}, "missing_raised_by"),
    ({"matter": MATTER, "raised_by": "Olivia", "risk_id": "R-9999"}, "not_found"),
    ({"matter": MATTER, "raised_by": "Olivia", "meeting_date": "2026-10-01"}, "meeting_in_past"),
    ({"matter": MATTER, "raised_by": "Olivia", "meeting_date": "next Tuesday"}, "invalid_date"),
])
def test_raise_early_warning_validation(svc, kwargs, code):
    out = svc.raise_early_warning(**kwargs)
    assert out["ok"] is False and out["error"] == code
    assert svc.list_early_warnings() == [], "nothing should be recorded when it is refused"


def test_response_deadline_follows_the_service_clock(empty):
    """Same one-clock rule as the rubric: overdue is measured against RiskService.now."""
    ew = empty.raise_early_warning(matter=MATTER, raised_by="Olivia")["early_warning"]
    assert ew["notified_date"] == "2026-11-08"
    assert ew["response_due_date"] == "2026-11-15", "notified + early_warning_response_days"
    assert ew["days_until_due"] == 7 and ew["overdue"] is False

    later = RiskService(empty.db_path, PROJECT, seed_dir=None,
                        now_fn=lambda: datetime(2026, 11, 20, 12, 0, tzinfo=ZoneInfo("Europe/London")))
    seen = later.list_early_warnings()[0]
    assert seen["overdue"] is True and seen["days_until_due"] == -5
    assert later.kpis()["early_warnings_overdue"] == 1


def test_early_warning_ids_keep_counting_past_nine(empty):
    """EW- is two letters, so an id offset written for R- would read '-0007' and reset the count."""
    for i in range(11):
        empty.raise_early_warning(matter=f"{MATTER} number {i}", raised_by="Olivia")
    ids = sorted(e["ew_id"] for e in empty.list_early_warnings())
    assert ids[-1] == "EW-0011" and len(set(ids)) == 11
    assert normalise_ew_id("early warning 11") == "EW-0011"


def test_closing_an_early_warning_records_the_outcome_and_date(svc):
    svc.raise_early_warning(matter=MATTER, raised_by="Olivia", risk_id="R-0035")
    out = svc.update_early_warning("EW-0001", changed_by="Nadia Rahman", status="Closed",
                                   outcome="Survey brought forward and design signed off",
                                   note="Closed at the early warning meeting")
    ew = out["early_warning"]
    assert sorted(out["changed"]) == ["outcome", "status"]
    assert ew["status"] == "Closed" and ew["closed_date"] == "2026-11-08"
    assert ("status", "Open", "Closed") in [(h["field"], h["old_value"], h["new_value"]) for h in ew["history"]]
    assert svc.list_early_warnings(status="Open") == []
    assert len(svc.list_early_warnings(status="Closed")) == 1

    reopened = svc.update_early_warning("EW-0001", changed_by="Nadia Rahman", status="Open")["early_warning"]
    assert reopened["closed_date"] is None, "reopening must not leave a closed date behind"


def test_a_notified_matter_cannot_be_quietly_rewritten(svc):
    """A notification that has been given is a record. Correcting it means closing and re-raising."""
    svc.raise_early_warning(matter=MATTER, raised_by="Olivia")
    out = svc.update_early_warning("EW-0001", changed_by="Nadia Rahman", matter="something else entirely")
    assert out["error"] == "unknown_fields"
    assert svc.get_early_warning("EW-0001")["early_warning"]["matter"] == MATTER


def test_early_warning_export_is_flat_enough_for_power_bi(svc):
    svc.raise_early_warning(matter=MATTER, raised_by="Olivia", risk_id="R-0035",
                            effects=["delay Completion", "increase the total of the Prices"])
    row = svc.export_rows("early_warnings")[0]
    assert row["effects"] == "delay Completion; increase the total of the Prices", "no JSON in a CSV cell"
    assert row["is_overdue"] == 0 and row["days_overdue"] == 0
    assert svc.export_rows("early_warning_history"), "the audit trail exports too"


def test_unknown_early_warning_id_is_reported_not_raised(svc):
    assert svc.get_early_warning("EW-0099")["error"] == "not_found"
    assert svc.get_early_warning("not an id")["error"] == "invalid_ew_id"


# -- the frozen clock -----------------------------------------------------------


def test_freeze_now_is_off_unless_it_is_set(monkeypatch):
    from app.config import load_settings

    monkeypatch.delenv("FREEZE_NOW", raising=False)
    assert load_settings().freeze_now is None


def test_freeze_now_is_read_as_a_datetime(monkeypatch):
    from app.config import load_settings

    monkeypatch.setenv("FREEZE_NOW", "2026-11-08T09:30:00")
    assert load_settings().freeze_now == datetime(2026, 11, 8, 9, 30)


def test_a_malformed_freeze_now_raises_rather_than_using_the_real_clock(monkeypatch):
    """Falling back silently would invalidate the run it was set for and say nothing."""
    from app.config import load_settings

    monkeypatch.setenv("FREEZE_NOW", "last Tuesday")
    with pytest.raises(ValueError, match="ISO 8601"):
        load_settings()


def test_freezing_the_clock_freezes_the_date_in_the_system_prompt():
    """The point of the setting: two runs an hour apart must send the same prompt.

    build_system_prompt takes its date from service.now(), so a frozen clock reaches the model as
    well as the rubric. Without this the prompt carries the real time and a two-week calendar, and
    no two eval runs are strictly comparable.
    """
    from app.prompts import build_system_prompt

    project = Project.load(ROOT / "data" / "project.json")
    frozen = datetime(2026, 11, 8, 9, 30, tzinfo=ZoneInfo("Europe/London"))
    service = RiskService(":memory:", project, now_fn=lambda: frozen)

    first = build_system_prompt(project, service.now())
    second = build_system_prompt(project, service.now())

    assert first == second
    assert "Sunday 08 November 2026, 09:30" in first
    assert "2026-11-08" in first          # the calendar block starts from the frozen day

