"""Speech-to-text (step 2) and text-to-speech (step 5) providers."""

from __future__ import annotations

import io
import logging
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


class BrowserTTS:
    """No server-side audio: the web page speaks the reply with the browser's built-in voice (free)."""

    name = "browser"

    def synthesize(self, text: str) -> tuple[bytes, str] | None:
        return None
