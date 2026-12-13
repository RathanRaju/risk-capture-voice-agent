"""Settings read from environment variables / .env file.

Providers are auto-detected from the API keys you set, so the simplest setups are:
  * only OPENAI_API_KEY      -> OpenAI for STT, LLM and TTS
  * only ANTHROPIC_API_KEY   -> Claude for the LLM, local Whisper for STT, browser voice for TTS
  * both keys                -> OpenAI STT + Claude LLM + OpenAI TTS
Set STT_PROVIDER / LLM_PROVIDER / TTS_PROVIDER to override.
"""

from __future__ import annotations

import os
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _freeze_now() -> datetime | None:
    """A fixed "now" for the whole app, or None for the real clock.

    For eval runs, not for production. The system prompt carries today's date, the time and a
    two-week calendar, so two runs minutes apart send the model genuinely different prompts and
    their results are not strictly comparable. Freezing it removes that. A naive value is read in
    the project's timezone by whoever owns the clock (RiskService); everything else follows, because
    the register has only one source of "now".

    A malformed value raises rather than falling back to the real clock: silently unfreezing would
    invalidate the run it was set for, and nothing would say so.
    """
    raw = _env("FREEZE_NOW").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        raise ValueError(f"FREEZE_NOW must be an ISO 8601 datetime, got {raw!r}") from None


def _temperature() -> float | None:
    """Sampling temperature for the OpenAI provider (the Anthropic SDK has no such parameter).

    Defaults to 0 so a given conversation replays the same way: the eval suite is unreadable
    otherwise. Set OPENAI_TEMPERATURE to "none" to leave it unset and get the model's own default back.
    """
    raw = _env("OPENAI_TEMPERATURE", "0").strip().lower()
    if raw in ("", "none", "default"):
        return None
    try:
        return float(raw)
    except ValueError:
        return 0.0


@dataclass
class Settings:
    project_config: Path
    db_path: Path

    llm_provider: str        # anthropic | openai
    stt_provider: str        # openai | local
    tts_provider: str        # openai | browser

    anthropic_model: str
    anthropic_effort: str
    openai_llm_model: str
    openai_reasoning_effort: str
    openai_temperature: float | None
    freeze_now: datetime | None

    openai_stt_model: str
    local_whisper_model: str

    openai_tts_model: str
    openai_tts_voice: str
    openai_tts_instructions: str

    livekit_tts_model: str
    livekit_voice_id: str
    livekit_sample_rate: int

    demo_access_code: str
    demo_daily_turns: int
    demo_session_turns: int

    @property
    def has_openai(self) -> bool:
        return bool(_env("OPENAI_API_KEY"))

    @property
    def has_anthropic(self) -> bool:
        return bool(_env("ANTHROPIC_API_KEY"))

    @property
    def has_livekit(self) -> bool:
        return bool(_env("LIVEKIT_API_KEY") and _env("LIVEKIT_API_SECRET"))


def load_settings() -> Settings:
    has_openai = bool(_env("OPENAI_API_KEY"))
    has_anthropic = bool(_env("ANTHROPIC_API_KEY"))

    llm = _env("LLM_PROVIDER").lower() or ("anthropic" if has_anthropic else "openai")
    stt = _env("STT_PROVIDER").lower() or ("openai" if has_openai else "local")
    has_livekit_voice = bool(_env("LIVEKIT_API_KEY") and _env("LIVEKIT_VOICE_ID"))
    tts = _env("TTS_PROVIDER").lower() or ("livekit" if has_livekit_voice else
                                           "openai" if has_openai else "browser")

    def path(name: str, default: str) -> Path:
        p = Path(_env(name, default))
        return p if p.is_absolute() else ROOT / p

    return Settings(
        project_config=path("PROJECT_CONFIG", "data/project.json"),
        db_path=path("DB_PATH", "data/risk_register.db"),
        llm_provider=llm,
        stt_provider=stt,
        tts_provider=tts,
        anthropic_model=_env("ANTHROPIC_MODEL", "claude-haiku-5-5"),
        anthropic_effort=_env("ANTHROPIC_EFFORT", "low"),
        openai_llm_model=_env("OPENAI_LLM_MODEL", "gpt-5.4-mini"),
        openai_reasoning_effort=_env("OPENAI_REASONING_EFFORT", "none"),
        openai_temperature=_temperature(),
        freeze_now=_freeze_now(),
        openai_stt_model=_env("OPENAI_STT_MODEL", "gpt-4o-mini-transcribe"),
        local_whisper_model=_env("LOCAL_WHISPER_MODEL", "base.en"),
        openai_tts_model=_env("OPENAI_TTS_MODEL", "gpt-4o-mini-tts"),
        openai_tts_voice=_env("OPENAI_TTS_VOICE", "coral"),
        openai_tts_instructions=_env(
            "OPENAI_TTS_INSTRUCTIONS",
            "Speak like a calm, experienced project risk manager on a phone call. Clear, friendly, natural pace, British English.",
        ),
        demo_access_code=_env("DEMO_ACCESS_CODE"),
        demo_daily_turns=int(_env("DEMO_DAILY_TURNS", "0") or 0),
        demo_session_turns=int(_env("DEMO_SESSION_TURNS", "0") or 0),
        livekit_tts_model=_env("LIVEKIT_TTS_MODEL", "cartesia/sonic-3"),
        livekit_voice_id=_env("LIVEKIT_VOICE_ID"),
        livekit_sample_rate=int(_env("LIVEKIT_SAMPLE_RATE", "24000")),
    )
