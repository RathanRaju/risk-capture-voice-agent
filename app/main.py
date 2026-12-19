"""FastAPI app: serves the test console, the voice/chat API, and CSV exports for Power BI.

Run:  uvicorn app.main:app --reload
Then open http://localhost:8000
"""

from __future__ import annotations

import csv
import io
import logging
from zoneinfo import ZoneInfo

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from .agent import VoiceAgent
from .config import ROOT, Settings, load_settings
from .demo import DemoBlocked, DemoGuard
from .llm import AnthropicLLM, OpenAILLM
from .project import Project
from .risk import RiskService
from .speech import BrowserTTS, LiveKitTTS, LocalWhisperSTT, OpenAISTT, OpenAITTS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("risk-voice-agent")

STATIC = ROOT / "static"
SEED_DIR = ROOT / "data"
MAX_AUDIO_BYTES = 10 * 1024 * 1024


def build_agent(settings: Settings) -> VoiceAgent:
    project = Project.load(settings.project_config)
    now_fn = None
    if settings.freeze_now is not None:
        frozen = settings.freeze_now
        if frozen.tzinfo is None:
            frozen = frozen.replace(tzinfo=ZoneInfo(project.c.get("timezone", "Europe/London")))
        now_fn = lambda: frozen  # noqa: E731 - one clock, so the prompt and the rubric both follow
        log.warning("FREEZE_NOW is set: the whole app thinks it is %s", frozen.isoformat())
    service = RiskService(settings.db_path, project, seed_dir=SEED_DIR, now_fn=now_fn)

    if settings.llm_provider == "anthropic":
        llm = AnthropicLLM(model=settings.anthropic_model, effort=settings.anthropic_effort)
    elif settings.llm_provider == "openai":
        llm = OpenAILLM(model=settings.openai_llm_model,
                        reasoning_effort=settings.openai_reasoning_effort,
                        temperature=settings.openai_temperature)
    else:
        raise ValueError(f"Unknown LLM_PROVIDER '{settings.llm_provider}' (use anthropic or openai)")

    # Domain words help speech-to-text with names and jargon
    people = ", ".join(p["name"] for p in project.people)
    hint = (f"Construction risk call for the {project.name} railway project. Terms: possession, isolation, OLE, "
            f"gantry, interlocking, culvert, viaduct, early warning, compensation event, mitigation. People: {people}.")
    if settings.stt_provider == "openai":
        stt = OpenAISTT(model=settings.openai_stt_model, hint=hint)
    elif settings.stt_provider == "local":
        stt = LocalWhisperSTT(model_size=settings.local_whisper_model)
    else:
        raise ValueError(f"Unknown STT_PROVIDER '{settings.stt_provider}' (use openai or local)")

    if settings.tts_provider == "openai":
        tts = OpenAITTS(model=settings.openai_tts_model, voice=settings.openai_tts_voice,
                        instructions=settings.openai_tts_instructions)
    elif settings.tts_provider == "livekit":
        tts = LiveKitTTS(model=settings.livekit_tts_model, voice=settings.livekit_voice_id,
                         sample_rate=settings.livekit_sample_rate)
    elif settings.tts_provider == "browser":
        tts = BrowserTTS()
    else:
        raise ValueError(f"Unknown TTS_PROVIDER '{settings.tts_provider}' "
                         f"(use openai, livekit or browser)")

    return VoiceAgent(service, llm, stt, tts)


def _check_keys(settings: Settings) -> list[str]:
    problems = []
    if settings.llm_provider == "anthropic" and not settings.has_anthropic:
        problems.append("LLM_PROVIDER is anthropic but ANTHROPIC_API_KEY is not set.")
    if settings.llm_provider == "openai" and not settings.has_openai:
        problems.append("LLM_PROVIDER is openai but OPENAI_API_KEY is not set.")
    if "openai" in (settings.stt_provider, settings.tts_provider) and not settings.has_openai:
        problems.append("OpenAI speech is selected but OPENAI_API_KEY is not set.")
    if settings.tts_provider == "livekit":
        if not settings.has_livekit:
            problems.append("TTS_PROVIDER is livekit but LIVEKIT_API_KEY / LIVEKIT_API_SECRET are not set.")
        if not settings.livekit_voice_id:
            problems.append("TTS_PROVIDER is livekit but LIVEKIT_VOICE_ID is not set, so you would get "
                            "the model's default voice rather than your cloned one.")
    return problems


class StartRequest(BaseModel):
    speak: bool = True


class ChatRequest(BaseModel):
    session_id: str
    text: str
    speak: bool = False


def create_app(agent: VoiceAgent | None = None, settings: Settings | None = None,
               guard: DemoGuard | None = None) -> FastAPI:
    settings = settings or load_settings()
    agent = agent or build_agent(settings)
    guard = guard or DemoGuard(settings.demo_access_code, settings.demo_daily_turns,
                               settings.demo_session_turns)
    problems = _check_keys(settings)
    for p in problems:
        log.warning(p)
    service = agent.service

    app = FastAPI(title="Risk Capture Voice Agent")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health():
        return {
            "project": agent.project.name,
            "today": service.today().isoformat(),
            "providers": {"stt": getattr(agent.stt, "name", None), "llm": agent.llm.name, "tts": agent.tts.name},
            "models": {"llm": getattr(agent.llm, "model", None),
                       # model_size first: LocalWhisperSTT.model is a lazy property that would try to
                       # load Whisper (and raise if it is not installed) just to report the model name.
                       "stt": getattr(agent.stt, "model_size", None) or getattr(agent.stt, "model", None),
                       "tts": getattr(agent.tts, "model", None)},
            "packages": agent.project.packages,
            "problems": problems,
            "demo": guard.status(),
        }

    # -- the call ---------------------------------------------------------------
    # These three reach a model, so they are the only ones the demo gate applies to.
    def _allow(request: Request, session_id: str = "") -> None:
        try:
            guard.consume(session_id, request.headers.get("X-Demo-Code", ""))
        except DemoBlocked as e:
            raise HTTPException(e.status_code, e.message) from None

    @app.post("/api/session")
    def start_session(request: Request, req: StartRequest | None = None):
        _allow(request)
        return agent.start_session(speak=(req.speak if req else True))

    @app.post("/api/voice")
    def voice(request: Request, session_id: str = Form(...), audio: UploadFile = File(...)):
        _allow(request, session_id)
        data = audio.file.read(MAX_AUDIO_BYTES + 1)
        if len(data) > MAX_AUDIO_BYTES:
            raise HTTPException(413, "Recording too long.")
        if len(data) < 500:
            raise HTTPException(400, "Recording was empty. Hold the button a little longer.")
        try:
            return agent.handle_audio(session_id, data, audio.filename or "speech.webm",
                                      audio.content_type or "audio/webm")
        except KeyError as e:
            raise HTTPException(404, str(e)) from None
        except Exception as e:
            log.exception("Voice turn failed")
            raise HTTPException(500, f"{type(e).__name__}: {e}") from None

    @app.post("/api/chat")
    def chat(request: Request, req: ChatRequest):
        _allow(request, req.session_id)
        if not req.text.strip():
            raise HTTPException(400, "Empty message.")
        try:
            return agent.handle_text(req.session_id, req.text, speak=req.speak)
        except KeyError as e:
            raise HTTPException(404, str(e)) from None

    # -- the register -----------------------------------------------------------
    @app.get("/api/risks")
    def risks(package: str | None = None, status: str | None = "Open", source: str | None = None):
        return service.list_risks(package=package, status=status or None, source=source)

    @app.get("/api/risks/{risk_id}")
    def risk(risk_id: str):
        result = service.get_risk(risk_id)
        if not result["ok"]:
            raise HTTPException(404, result["message"])
        return result["risk"]

    @app.get("/api/early-warnings")
    def early_warnings(status: str | None = "Open", risk_id: str | None = None, overdue_only: bool = False):
        return service.list_early_warnings(status=status or None, risk_id=risk_id, overdue_only=overdue_only)

    @app.get("/api/early-warnings/{ew_id}")
    def early_warning(ew_id: str):
        result = service.get_early_warning(ew_id)
        if not result["ok"]:
            raise HTTPException(404, result["message"])
        return result["early_warning"]

    @app.get("/api/kpis")
    def kpis():
        return service.kpis()

    @app.get("/api/risk-profile")
    def risk_profile():
        return service.risk_profile()

    @app.get("/api/export/{table}.csv")
    def export(table: str):
        allowed = ("risks", "mitigations", "early_warnings", "history", "early_warning_history")
        if table not in allowed:
            raise HTTPException(404, f"Use one of: {', '.join(allowed)}.")
        rows = service.export_rows(table)
        buf = io.StringIO()
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="{table}.csv"'})

    return app


app = create_app()
