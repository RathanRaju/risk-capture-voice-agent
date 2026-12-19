"""End-to-end pipeline test with fake STT/LLM/TTS: audio in -> risk on the register -> audio out."""

import base64
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.agent import VoiceAgent
from app.config import load_settings
from app.llm import ToolCall, TurnResult
from app.main import create_app
from app.project import Project
from app.risk import RiskService
from app.speech import BrowserTTS, LocalWhisperSTT

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 8, 12, 0, tzinfo=ZoneInfo("Europe/London"))

DRAFT = dict(title="Uncharted cable near Bridge NB22 OLE foundations",
             cause="Utility records along the cess at Bridge NB22 are incomplete",
             event="OLE foundation piling strikes an uncharted signalling cable",
             effect="Piling stops for 2 weeks and foundations are redesigned, about £60k",
             package="OLE", category="Utilities", owner="Grace Okafor",
             likelihood=3, cost_impact=3, time_impact=2, proximity_date="2027-02-01",
             mitigations=[{"action": "Ground penetrating radar survey at each foundation",
                           "owner": "Liam Walsh", "due_date": "2026-12-15"}])


class FakeSTT:
    name = "fake"

    def __init__(self, lines):
        self.lines = list(lines)

    def transcribe(self, audio, filename, content_type):
        return self.lines.pop(0)


class FakeTTS:
    name = "fake"

    def synthesize(self, text):
        return (b"MP3:" + text.encode(), "audio/mpeg")


class ScriptedLLM:
    """Pretends to be the model: search + quality check on turn one, create on turn two."""

    name = "scripted"
    model = "scripted"

    def run_turn(self, history, system, user_text, run_tool):
        assert "Sunday 08 November 2026" in system and "Grace Okafor" in system
        history.append(user_text)
        calls = []
        if "cable" in user_text:
            for name, args in (("search_risks", {"query": "cable OLE foundation piling", "package": "OLE"}),
                               ("check_risk_quality", DRAFT)):
                calls.append(ToolCall(name, args, run_tool(name, args), 1))
            q = calls[1].output
            return TurnResult(f"{q['summary']} That's {q['rating']}. Shall I log it?", calls, llm_ms=5)
        args = {"raised_by": "Liam", **DRAFT}
        out = run_tool("create_risk", args)
        return TurnResult(f"Logged as {out['risk']['risk_id_spoken']}.", [ToolCall("create_risk", args, out, 1)],
                          llm_ms=5)


@pytest.fixture
def client(tmp_path):
    service = RiskService(tmp_path / "t.db", Project.load(ROOT / "data" / "project.json"),
                          seed_dir=ROOT / "data", now_fn=lambda: NOW)
    stt = FakeSTT(["Liam here on OLE, we might hit a cable piling the foundations at NB22", "Yes, log it"])
    return TestClient(create_app(agent=VoiceAgent(service, ScriptedLLM(), stt, FakeTTS()), settings=load_settings()))


def test_full_voice_pipeline(client):
    assert client.get("/api/health").json()["providers"] == {"stt": "fake", "llm": "scripted", "tts": "fake"}
    before = client.get("/api/kpis").json()

    start = client.post("/api/session", json={"speak": True}).json()
    assert "risk capture assistant" in start["reply"]
    assert base64.b64decode(start["audio_b64"]).startswith(b"MP3:")
    sid = start["session_id"]
    audio = b"\x1aE\xdf\xa3" + b"\x00" * 2000

    r1 = client.post("/api/voice", data={"session_id": sid}, files={"audio": ("s.webm", audio, "audio/webm")}).json()
    names = [c["name"] for c in r1["tool_calls"]]
    assert names == ["search_risks", "check_risk_quality"]
    assert r1["tool_calls"][0]["output"]["count"] >= 1          # the seeded OLE foundation clash risk
    assert r1["tool_calls"][1]["output"]["quality_score"] == 100
    assert r1["reply"].startswith("Because utility records")

    r2 = client.post("/api/voice", data={"session_id": sid}, files={"audio": ("s.webm", audio, "audio/webm")}).json()
    risk = r2["tool_calls"][0]["output"]["risk"]
    assert r2["reply"] == f"Logged as {risk['risk_id_spoken']}."
    assert risk["raised_by"] == "Liam Walsh" and risk["source"] == "voice"

    after = client.get("/api/kpis").json()
    assert after["open_risks"] == before["open_risks"] + 1 and after["captured_by_voice"] == 1
    detail = client.get(f"/api/risks/{risk['risk_id']}").json()
    assert detail["mitigations"][0]["owner"] == "Liam Walsh"
    voice_only = client.get("/api/risks", params={"source": "voice"}).json()
    assert [r["risk_id"] for r in voice_only] == [risk["risk_id"]]


def test_exports_and_errors(client):
    csv_text = client.get("/api/export/risks.csv").text
    assert csv_text.splitlines()[0].startswith("risk_id,title,package")
    assert "is_overdue" in client.get("/api/export/mitigations.csv").text.splitlines()[0]
    assert client.get("/api/export/secrets.csv").status_code == 404
    assert client.get("/api/risks/R-9999").status_code == 404
    assert client.post("/api/chat", json={"session_id": "nope", "text": "hi"}).status_code == 404
    assert client.get("/").status_code == 200


def test_dashboard_has_risk_scores_and_a_theme_switch(client):
    page = client.get("/").text
    assert 'id="scoreCard"' in page and "/api/risk-profile" in page
    assert 'id="themeLight"' in page and 'id="themeDark"' in page
    # Both ways into dark mode exist: the visitor's choice and the system setting.
    assert ':root[data-theme="dark"]' in page and ':root:not([data-theme="light"])' in page
    profile = client.get("/api/risk-profile").json()
    assert len(profile["cells"]) == 25 and profile["top_risks"]
    kpis = client.get("/api/kpis").json()
    assert kpis["avg_risk_rating"] in ("Red", "Amber", "Green") and kpis["max_risk_rating"] == "Red"


def test_health_reports_local_whisper_without_loading_it(tmp_path):
    """/api/health must not touch LocalWhisperSTT.model: it is a lazy property that loads
    (or fails to import) faster-whisper. With no API keys set, STT defaults to 'local', so
    this is the state a first-time user hits before installing requirements-local.txt."""
    service = RiskService(tmp_path / "t.db", Project.load(ROOT / "data" / "project.json"),
                          seed_dir=ROOT / "data", now_fn=lambda: NOW)
    stt = LocalWhisperSTT(model_size="base.en")
    client = TestClient(create_app(agent=VoiceAgent(service, ScriptedLLM(), stt, BrowserTTS()),
                                   settings=load_settings()))

    body = client.get("/api/health").json()

    assert body["providers"]["stt"] == "local"
    assert body["models"]["stt"] == "base.en"
    assert stt._model is None, "health should not have loaded the Whisper model"


class ExplodingTTS:
    """A TTS provider having a bad day (LiveKit outage, expired key, quota)."""

    name = "exploding"

    def synthesize(self, text):
        raise RuntimeError("websocket closed")


def test_a_failing_tts_does_not_break_the_call(tmp_path):
    """The reply must still come back so the page can speak it with the browser voice.

    This matters most for LiveKit: a cloned voice is a nice-to-have, and losing it should
    cost you the audio, never the conversation.
    """
    service = RiskService(tmp_path / "t.db", Project.load(ROOT / "data" / "project.json"),
                          seed_dir=ROOT / "data", now_fn=lambda: NOW)
    agent = VoiceAgent(service, ScriptedLLM(), FakeSTT(["anything"]), ExplodingTTS())
    client = TestClient(create_app(agent=agent, settings=load_settings()))

    start = client.post("/api/session", json={"speak": True}).json()
    assert "risk capture assistant" in start["reply"]
    assert start["audio_b64"] is None, "no audio, but the text survived"

    out = client.post("/api/chat", json={"session_id": start["session_id"], "text": "hello",
                                         "speak": True}).json()
    assert out["reply"]
    assert out["audio_b64"] is None


# -- early warning register ------------------------------------------------------

def _service(tmp_path):
    return RiskService(tmp_path / "ew.db", Project.load(ROOT / "data" / "project.json"),
                       seed_dir=ROOT / "data", now_fn=lambda: NOW)


def test_early_warning_routes_and_export(tmp_path):
    service = _service(tmp_path)
    client = TestClient(create_app(agent=VoiceAgent(service, ScriptedLLM(), FakeSTT([]), BrowserTTS()),
                                   settings=load_settings()))

    assert client.get("/api/early-warnings").json() == []

    service.raise_early_warning(
        matter="The Carr Brook culvert survey has slipped so the flood design will not be signed off",
        raised_by="Olivia", risk_id="R-0035", effects=["delay Completion"])

    listed = client.get("/api/early-warnings").json()
    assert [e["ew_id"] for e in listed] == ["EW-0001"]
    assert listed[0]["risk_id"] == "R-0035"

    assert client.get("/api/early-warnings/EW-0001").json()["matter"].startswith("The Carr Brook")
    assert client.get("/api/early-warnings/1").status_code == 200, "loose ids are fine on the API too"
    assert client.get("/api/early-warnings/EW-0099").status_code == 404

    assert client.get("/api/early-warnings?risk_id=R-0001").json() == []
    assert client.get("/api/early-warnings?overdue_only=true").json() == []

    csv_body = client.get("/api/export/early_warnings.csv").text
    assert csv_body.splitlines()[0].startswith("ew_id,risk_id,matter")
    assert "EW-0001" in csv_body
    assert client.get("/api/export/early_warning_history.csv").status_code == 200
    assert client.get("/api/export/nonsense.csv").status_code == 404

    kpis = client.get("/api/kpis").json()
    assert kpis["early_warnings_open"] == 1 and kpis["early_warnings_overdue"] == 0


def test_raise_early_warning_through_the_tool_layer(tmp_path):
    """The dispatcher filters arguments by the declared schema, so the list must survive."""
    from app.tools import ToolExecutor

    service = _service(tmp_path)
    run = ToolExecutor(service)
    out = run("raise_early_warning", {
        "matter": "The route operator may cancel the down line access on the 22nd of November",
        "raised_by": "Fatima", "risk_id": "R-0019",
        "effects": ["delay meeting a Key Date"],
        "nonsense_arg": "should be dropped",
    })
    assert out["ok"], out
    assert out["early_warning"]["effects"] == ["delay meeting a Key Date"]
    assert out["early_warning"]["risk_id"] == "R-0019"

    bad = run("raise_early_warning", {"matter": "too short", "raised_by": "Fatima"})
    assert bad["ok"] is False and bad["error"] == "missing_matter"
