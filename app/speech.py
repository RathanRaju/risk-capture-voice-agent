"""Speech-to-text (step 2) and text-to-speech (step 5) providers."""

from __future__ import annotations

import asyncio
import io
import logging
import wave
from typing import Any, Protocol

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Speech to text
# ---------------------------------------------------------------------------

class STTProvider(Protocol):
    name: str

    def transcribe(self, audio: bytes, filename: str, content_type: str) -> str: ...


class OpenAISTT:
    """OpenAI transcription API (gpt-4o-mini-transcribe by default)."""

    name = "openai"

    def __init__(self, model: str = "gpt-4o-mini-transcribe", hint: str = "", client: Any = None):
        self.model = model
        self.hint = hint
        self._client = client

    @property
    def client(self):
        if self._client is None:
            import openai
            self._client = openai.OpenAI()
        return self._client

    def transcribe(self, audio: bytes, filename: str, content_type: str) -> str:
        kwargs = dict(model=self.model, file=(filename, audio, content_type), language="en")
        if self.hint:
            kwargs["prompt"] = self.hint
        resp = self.client.audio.transcriptions.create(**kwargs)
        return (getattr(resp, "text", None) or str(resp)).strip()


class LocalWhisperSTT:
    """Free, offline transcription with faster-whisper (pip install -r requirements-local.txt).

    The model downloads on first use (base.en is about 150 MB). Slower than the API on a laptop CPU,
    but costs nothing.
    """

    name = "local"

    def __init__(self, model_size: str = "base.en"):
        self.model_size = model_size
        self._model = None

    @property
    def model(self):
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as e:
                raise RuntimeError(
                    "Local speech-to-text needs faster-whisper. Run: pip install -r requirements-local.txt "
                    "(or set OPENAI_API_KEY to use OpenAI transcription)."
                ) from e
            log.info("Loading Whisper model %s (first run downloads it)...", self.model_size)
            self._model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
        return self._model

    def transcribe(self, audio: bytes, filename: str, content_type: str) -> str:
        segments, _info = self.model.transcribe(io.BytesIO(audio), language="en", vad_filter=True, beam_size=1)
        return " ".join(s.text.strip() for s in segments).strip()


# ---------------------------------------------------------------------------
# Text to speech
# ---------------------------------------------------------------------------

class TTSProvider(Protocol):
    name: str

    def synthesize(self, text: str) -> tuple[bytes, str] | None: ...


class OpenAITTS:
    """OpenAI speech API (gpt-4o-mini-tts by default). Returns MP3 bytes."""

    name = "openai"

    def __init__(self, model: str = "gpt-4o-mini-tts", voice: str = "coral", instructions: str = "",
                 client: Any = None):
        self.model = model
        self.voice = voice
        self.instructions = instructions
        self._client = client

    @property
    def client(self):
        if self._client is None:
            import openai
            self._client = openai.OpenAI()
        return self._client

    def synthesize(self, text: str) -> tuple[bytes, str] | None:
        kwargs = dict(model=self.model, voice=self.voice, input=text, response_format="mp3")
        if self.instructions and not self.model.startswith("tts-1"):  # tts-1 models don't take instructions
            kwargs["instructions"] = self.instructions
        resp = self.client.audio.speech.create(**kwargs)
        return resp.content, "audio/mpeg"


class LiveKitTTS:
    """LiveKit Inference TTS, so the agent can speak in a cloned voice, including your own.

    Create the clone in the LiveKit Cloud dashboard (Voices -> Custom voices): upload or record
    about ten seconds, and LiveKit clones it to every supported provider on your plan. It gives
    you a voice id like v_RT5PsNhXvMaB; put that in LIVEKIT_VOICE_ID. Custom voices need a paid
    LiveKit Cloud plan, and cloning someone else's voice needs their consent.

    LiveKit streams raw PCM over a WebSocket, which suits a realtime agent. This pipeline is
    turn-based and the browser wants one playable blob, so we drain the stream and wrap the
    PCM in a WAV container.

    Each call builds its own engine. The SDK's HTTP session binds to the event loop that created
    it, and every turn here runs its own short-lived loop, so a cached engine would break on the
    second call. One extra WebSocket handshake per turn is a fair price for not having to pin a
    background loop to the process.
    """

    name = "livekit"

    def __init__(self, model: str = "cartesia/sonic-3", voice: str = "", sample_rate: int = 24000,
                 engine: Any = None):
        self.model = model
        self.voice = voice
        self.sample_rate = sample_rate
        self._engine = engine  # injected in tests; otherwise built per call

    def _build_engine(self):
        try:
            from livekit.agents import inference
        except ImportError as e:
            raise RuntimeError(
                "LiveKit text-to-speech needs the livekit-agents SDK. Run: "
                "pip install -r requirements-livekit.txt (or set TTS_PROVIDER=openai)."
            ) from e
        kwargs: dict[str, Any] = {"model": self.model, "sample_rate": self.sample_rate}
        if self.voice:
            kwargs["voice"] = self.voice
        # api_key / api_secret / base_url come from LIVEKIT_API_KEY, LIVEKIT_API_SECRET and
        # LIVEKIT_URL, which config.py has already loaded out of .env.
        return inference.TTS(**kwargs)

    def synthesize(self, text: str) -> tuple[bytes, str] | None:
        if not text.strip():
            return None
        return asyncio.run(self._synthesize(text))

    async def _synthesize(self, text: str) -> tuple[bytes, str] | None:
        engine = self._engine or self._build_engine()
        owned = self._engine is None
        chunks: list[bytes] = []
        rate, channels = self.sample_rate, 1
        try:
            stream = engine.synthesize(text)
            try:
                async for event in stream:
                    frame = event.frame
                    chunks.append(bytes(frame.data))
                    rate, channels = frame.sample_rate, frame.num_channels
            finally:
                await stream.aclose()
        finally:
            if owned:
                await engine.aclose()

        pcm = b"".join(chunks)
        if not pcm:
            log.warning("LiveKit returned no audio for %r", text[:60])
            return None
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(channels)
            wav.setsampwidth(2)          # LiveKit Inference returns pcm_s16le
            wav.setframerate(rate)
            wav.writeframes(pcm)
        return buf.getvalue(), "audio/wav"


class BrowserTTS:
    """No server-side audio: the web page speaks the reply with the browser's built-in voice (free)."""

    name = "browser"

    def synthesize(self, text: str) -> tuple[bytes, str] | None:
        return None
