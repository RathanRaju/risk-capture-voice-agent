"""The access gate and spend caps that make a public deployment safe to leave up.

The property that matters most: when the budget runs out, the costly routes stop and
everything free keeps working. A visitor who arrives after the cap should still see the
register, the early warnings and the exports, not a dead page.
"""

from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.agent import VoiceAgent
from app.config import load_settings
from app.demo import DemoBlocked, DemoGuard
from app.llm import TurnResult
from app.main import create_app
from app.project import Project
from app.risk import RiskService

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 8, 12, 0, tzinfo=ZoneInfo("Europe/London"))


class QuietLLM:
    name = "quiet"
    model = "quiet"

    def run_turn(self, history, system, user_text, run_tool):
        history.append(user_text)
        return TurnResult("Noted.", [], llm_ms=1)


class SilentTTS:
    name = "silent"

    def synthesize(self, text):
        return None


def _client(tmp_path, guard=None):
    service = RiskService(tmp_path / "d.db", Project.load(ROOT / "data" / "project.json"),
                          seed_dir=ROOT / "data", now_fn=lambda: NOW)
    agent = VoiceAgent(service, QuietLLM(), None, SilentTTS())
    return TestClient(create_app(agent=agent, settings=load_settings(), guard=guard))


# -- the guard on its own --------------------------------------------------------

def test_the_gate_is_off_unless_configured():
    """Running locally must be unchanged by any of this."""
    guard = DemoGuard()
    assert guard.enabled is False
    for _ in range(100):
        guard.consume("s1", "")          # no code, no cap, no complaint
    assert guard.status()["turns_left_today"] is None


def test_a_wrong_or_missing_code_is_refused():
    guard = DemoGuard(access_code="northbridge")
    for bad in ("", "  ", "Northbridge", "north bridge", "nothbridge"):
        with pytest.raises(DemoBlocked) as e:
            guard.consume("s1", bad)
        assert e.value.status_code == 401
    guard.consume("s1", "northbridge")
    guard.consume("s1", " northbridge ")   # surrounding whitespace is forgiven


def test_a_session_cannot_eat_the_whole_day():
    guard = DemoGuard(daily_turns=100, session_turns=3)
    for _ in range(3):
        guard.consume("s1")
    with pytest.raises(DemoBlocked) as e:
        guard.consume("s1")
    assert e.value.status_code == 429 and "3 turns" in e.value.message
    guard.consume("s2")   # a different caller is unaffected


def test_the_daily_cap_holds_across_sessions_and_rolls_at_midnight_utc():
    day = {"now": datetime(2026, 11, 8, 23, 50, tzinfo=timezone.utc)}
    guard = DemoGuard(daily_turns=2, now_fn=lambda: day["now"])
    guard.consume("s1")
    guard.consume("s2")
    with pytest.raises(DemoBlocked) as e:
        guard.consume("s3")
    assert e.value.status_code == 429 and "today's budget" in e.value.message
    assert guard.status()["turns_left_today"] == 0

    day["now"] = datetime(2026, 11, 9, 0, 10, tzinfo=timezone.utc)
    guard.consume("s3")
    assert guard.status()["turns_left_today"] == 1


def test_a_rejected_code_costs_nothing():
    """Otherwise a bot that never guesses the code could still drain the day's budget."""
    guard = DemoGuard(access_code="northbridge", daily_turns=5)
    for _ in range(50):
        with pytest.raises(DemoBlocked):
            guard.consume("bot", "guessing")
    assert guard.status()["turns_used_today"] == 0
    guard.consume("s1", "northbridge")
    assert guard.status()["turns_used_today"] == 1


def test_a_turn_is_reserved_not_counted_afterwards():
    """A turn that fails has still been paid for, so it must still count."""
    guard = DemoGuard(daily_turns=1)
    guard.consume("s1")
    with pytest.raises(DemoBlocked):
        guard.consume("s1")


# -- the gate on the routes ------------------------------------------------------

def test_costly_routes_need_the_code_and_free_ones_never_do(tmp_path):
    client = _client(tmp_path, DemoGuard(access_code="northbridge"))

    assert client.post("/api/session").status_code == 401
    assert client.post("/api/chat", json={"session_id": "x", "text": "hello"}).status_code == 401
    assert client.post("/api/voice", files={"audio": ("a.webm", b"x" * 600, "audio/webm")},
                       data={"session_id": "x"}).status_code == 401

    # Nothing that costs money to serve is behind the gate.
    for path in ("/api/health", "/api/risks", "/api/kpis", "/api/risk-profile", "/api/early-warnings",
                 "/api/export/risks.csv", "/api/export/early_warnings.csv", "/"):
        assert client.get(path).status_code == 200, path

    started = client.post("/api/session", headers={"X-Demo-Code": "northbridge"})
    assert started.status_code == 200 and started.json()["session_id"]


def test_when_the_budget_runs_out_the_register_stays_up(tmp_path):
    """The whole point of capping rather than taking the site down."""
    client = _client(tmp_path, DemoGuard(daily_turns=1))

    sid = client.post("/api/session").json()["session_id"]
    blocked = client.post("/api/chat", json={"session_id": sid, "text": "hello"})
    assert blocked.status_code == 429
    assert "register below is still live" in blocked.json()["detail"]

    assert len(client.get("/api/risks").json()) == 43
    assert client.get("/api/kpis").json()["open_risks"] == 43
    assert client.get("/api/export/risks.csv").status_code == 200


def test_health_reports_the_budget_so_the_page_can_warn_first(tmp_path):
    client = _client(tmp_path, DemoGuard(access_code="x", daily_turns=10, session_turns=4))
    demo = client.get("/api/health").json()["demo"]
    assert demo == {"enabled": True, "code_required": True, "daily_turns": 10,
                    "turns_used_today": 0, "turns_left_today": 10, "session_turns": 4}

    client.post("/api/session", headers={"X-Demo-Code": "x"})
    assert client.get("/api/health").json()["demo"]["turns_left_today"] == 9


def test_an_ungated_deployment_behaves_exactly_as_before(tmp_path):
    client = _client(tmp_path)
    assert client.get("/api/health").json()["demo"]["enabled"] is False
    sid = client.post("/api/session").json()["session_id"]
    for _ in range(5):
        assert client.post("/api/chat", json={"session_id": sid, "text": "hello"}).status_code == 200
