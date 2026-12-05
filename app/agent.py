"""The voice agent: runs the 5-step workflow for each thing the caller says.

    1. Caller speaks          -> audio from the browser (or a phone line later)
    2. Speech to text (STT)   -> app/speech.py
    3. LLM understands        -> app/llm.py + app/prompts.py
    4. Agent calls a tool     -> app/tools.py -> app/risk.py -> SQLite risk register
    5. Text to speech (TTS)   -> app/speech.py -> audio back to the caller
"""

from __future__ import annotations

import base64
import logging
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field

from .llm import FALLBACK_REPLY, LLMProvider
from .prompts import build_system_prompt
from .risk import RiskService
from .speech import STTProvider, TTSProvider
from .tools import ToolExecutor

log = logging.getLogger(__name__)

SESSION_TTL_SECONDS = 60 * 60


@dataclass
class Session:
    id: str
    history: list = field(default_factory=list)       # provider-native LLM messages
    transcript: list = field(default_factory=list)    # for display / debugging
    created: float = field(default_factory=time.time)
    lock: threading.Lock = field(default_factory=threading.Lock)


class VoiceAgent:
    def __init__(self, service: RiskService, llm: LLMProvider, stt: STTProvider | None, tts: TTSProvider):
        self.service = service
        self.project = service.p
        self.llm = llm
        self.stt = stt
        self.tts = tts
        self.run_tool = ToolExecutor(service)
        self.sessions: dict[str, Session] = {}

    # -- sessions ---------------------------------------------------------------
    def _cleanup(self) -> None:
        cutoff = time.time() - SESSION_TTL_SECONDS
        for sid in [s for s, v in self.sessions.items() if v.created < cutoff]:
            self.sessions.pop(sid, None)

    def get_session(self, session_id: str) -> Session:
        session = self.sessions.get(session_id)
        if not session:
            raise KeyError("Unknown or expired session. Start a new call.")
        return session

    def start_session(self, speak: bool = True) -> dict:
        self._cleanup()
        session = Session(id=uuid.uuid4().hex)
        self.sessions[session.id] = session
        greeting = self.project.c["greeting"]
        session.transcript.append({"role": "agent", "text": greeting})
        out = {"session_id": session.id, "reply": greeting, "timings": {}}
        if speak:
            out.update(self._speak(greeting, out["timings"]))
        return out

    # -- pipeline steps ---------------------------------------------------------
    def _speak(self, text: str, timings: dict) -> dict:
        t0 = time.perf_counter()
        try:
            audio = self.tts.synthesize(text)
        except Exception:
            log.exception("TTS failed; the page will fall back to the browser voice")
            audio = None
        timings["tts_ms"] = int((time.perf_counter() - t0) * 1000)
        if not audio:
            return {"audio_b64": None, "audio_mime": None}
        data, mime = audio
        return {"audio_b64": base64.b64encode(data).decode("ascii"), "audio_mime": mime}

    def _think(self, session: Session, caller_text: str, timings: dict) -> dict:
        system = build_system_prompt(self.project, self.service.now())
        t0 = time.perf_counter()
        try:
            turn = self.llm.run_turn(session.history, system, caller_text, self.run_tool)
            reply, calls = turn.reply, [asdict(c) for c in turn.tool_calls]
            timings["llm_ms"], timings["tool_ms"] = turn.llm_ms, turn.tool_ms
        except Exception as e:
            log.exception("LLM call failed")
            reply, calls = FALLBACK_REPLY, []
            timings["llm_error"] = f"{type(e).__name__}: {e}"
        timings["think_ms"] = int((time.perf_counter() - t0) * 1000)
        session.transcript.append({"role": "caller", "text": caller_text})
        session.transcript.append({"role": "agent", "text": reply})
        return {"reply": reply, "tool_calls": calls}

    # -- entry points -----------------------------------------------------------
    def handle_text(self, session_id: str, text: str, speak: bool = False) -> dict:
        """Skip STT: test the brain from the keyboard."""
        session = self.get_session(session_id)
        with session.lock:
            t_start = time.perf_counter()
            timings: dict = {}
            out = {"transcript": text, **self._think(session, text.strip(), timings)}
            if speak:
                out.update(self._speak(out["reply"], timings))
            timings["total_ms"] = int((time.perf_counter() - t_start) * 1000)
            return {**out, "timings": timings}

    def handle_audio(self, session_id: str, audio: bytes, filename: str, content_type: str) -> dict:
        """The full 5-step pipeline for one thing the caller said."""
        session = self.get_session(session_id)
        if self.stt is None:
            raise RuntimeError("No speech-to-text provider configured.")
        with session.lock:
            t_start = time.perf_counter()
            timings: dict = {}
            t0 = time.perf_counter()
            text = self.stt.transcribe(audio, filename, content_type)                 # step 2
            timings["stt_ms"] = int((time.perf_counter() - t0) * 1000)
            if not text or not text.strip(" .,!?"):
                out = {"transcript": "", "reply": "Sorry, I didn't catch that. Could you say it again?",
                       "tool_calls": []}
            else:
                out = {"transcript": text, **self._think(session, text, timings)}        # steps 3 and 4
            out.update(self._speak(out["reply"], timings))                          # step 5
            timings["total_ms"] = int((time.perf_counter() - t_start) * 1000)
            return {**out, "timings": timings}
