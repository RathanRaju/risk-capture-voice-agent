"""Check the real Anthropic / OpenAI SDK code paths against a fake HTTP server (no network, no cost).

These prove the tool-use loop sends correctly shaped requests and parses real SDK response objects.
"""

import io
import json

import anthropic
import httpx2
import openai

from app.llm import AnthropicLLM, OpenAILLM
from app.speech import OpenAISTT, OpenAITTS


def recorder(responses):
    seen = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content) if request.headers.get("content-type", "").startswith("application/json") else None
        seen.append({"url": str(request.url), "body": body, "headers": dict(request.headers), "raw": request.content})
        status, payload = responses.pop(0)
        if isinstance(payload, bytes):
            return httpx2.Response(status, content=payload, headers={"content-type": "audio/mpeg"})
        return httpx2.Response(status, json=payload)

    return seen, httpx2.Client(transport=httpx2.MockTransport(handler))


def fake_tool(name, args):
    return {"ok": True, "count": 1, "echo": [name, args]}


def test_anthropic_tool_loop():
    responses = [
        (200, {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
               "content": [{"type": "thinking", "thinking": "check for duplicates", "signature": "sig123"},
                           {"type": "tool_use", "id": "toolu_1", "name": "search_risks",
                            "input": {"query": "gas main diversion station"}}],
               "stop_reason": "tool_use", "stop_sequence": None,
               "usage": {"input_tokens": 10, "output_tokens": 5}}),
        (200, {"id": "msg_2", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
               "content": [{"type": "text", "text": "There's a similar risk already, R 13. Is it the same one?"}],
               "stop_reason": "end_turn", "stop_sequence": None,
               "usage": {"input_tokens": 20, "output_tokens": 8}}),
    ]
    seen, http = recorder(responses)
    llm = AnthropicLLM(effort="low", client=anthropic.Anthropic(api_key="k", http_client=http, max_retries=0))
    history = []
    result = llm.run_turn(history, "SYSTEM", "The gas main diversion at Eastgate might be late", fake_tool)

    assert result.reply == "There's a similar risk already, R 13. Is it the same one?"
    assert result.tool_calls[0].name == "search_risks"
    first, second = seen[0]["body"], seen[1]["body"]
    assert first["model"] == "claude-haiku-5-5" and first["system"] == "SYSTEM"
    assert first["output_config"] == {"effort": "low"}
    assert "temperature" not in first
    assert first["tools"][0]["name"] == "search_risks" and first["tools"][0]["input_schema"]["required"] == ["query"]
    # Second request carries the assistant turn (thinking + tool_use) and the tool_result
    assistant = second["messages"][1]
    assert [b["type"] for b in assistant["content"]] == ["thinking", "tool_use"]
    assert assistant["content"][0]["signature"] == "sig123"
    tool_result = second["messages"][2]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "toolu_1"
    assert json.loads(tool_result["content"])["count"] == 1
    assert len(history) == 4  # user, assistant(tool_use), user(tool_result), assistant(text)
    print("anthropic-version header:", seen[0]["headers"].get("anthropic-version"))


def test_anthropic_failure_leaves_history_untouched():
    seen, http = recorder([(500, {"type": "error", "error": {"type": "api_error", "message": "boom"}})])
    llm = AnthropicLLM(client=anthropic.Anthropic(api_key="k", http_client=http, max_retries=0))
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    try:
        llm.run_turn(history, "S", "log a risk", fake_tool)
    except anthropic.APIError:
        pass
    assert len(history) == 2


def test_openai_tool_loop():
    responses = [
        (200, {"id": "c1", "object": "chat.completion", "created": 1, "model": "gpt-5.4-mini",
               "choices": [{"index": 0, "finish_reason": "tool_calls",
                            "message": {"role": "assistant", "content": None,
                                        "tool_calls": [{"id": "call_1", "type": "function",
                                                        "function": {"name": "search_risks",
                                                                     "arguments": "{\"query\":\"steel gantry fabrication\"}"}}]}}]}),
        (200, {"id": "c2", "object": "chat.completion", "created": 2, "model": "gpt-5.4-mini",
               "choices": [{"index": 0, "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "That one's already on the register as R 46."}}]}),
    ]
    seen, http = recorder(responses)
    llm = OpenAILLM(client=openai.OpenAI(api_key="k", http_client=http, max_retries=0))
    history = []
    result = llm.run_turn(history, "SYSTEM", "Steel for the gantries might be late", fake_tool)
    assert result.reply == "That one's already on the register as R 46."
    first, second = seen[0]["body"], seen[1]["body"]
    assert first["messages"][0] == {"role": "system", "content": "SYSTEM"}
    assert first["reasoning_effort"] == "none"  # tools + any other effort is a 400
    assert first["temperature"] == 0  # reproducible by default; see OpenAILLM.temperature
    assert first["tools"][0]["function"]["name"] == "search_risks"
    assert second["messages"][-1]["role"] == "tool" and second["messages"][-1]["tool_call_id"] == "call_1"
    assert history[-1] == {"role": "assistant", "content": "That one's already on the register as R 46."}


def test_openai_drops_reasoning_effort_when_the_model_rejects_it():
    """The live 400 from the first real call: reasoning models refuse the parameter with tools.

    Verbatim from the Render log on 2026-12-12. We retry once without it rather than losing the
    caller's turn, and remember, so only the first turn in a process pays for the round trip.
    """
    refusal = {"error": {"message": "Function tools with reasoning_effort are not supported for "
                                    "gpt-5.4-mini in /v1/chat/completions. To use function tools, "
                                    "use /v1/responses or set reasoning_effort to 'none'.",
                         "type": "invalid_request_error", "param": None, "code": None}}
    reply = {"id": "c1", "object": "chat.completion", "created": 1, "model": "gpt-5.4-mini",
             "choices": [{"index": 0, "finish_reason": "stop",
                          "message": {"role": "assistant", "content": "Who am I speaking to?"}}]}
    seen, http = recorder([(400, refusal), (200, reply)])
    llm = OpenAILLM(reasoning_effort="low",
                    client=openai.OpenAI(api_key="k", http_client=http, max_retries=0))
    history = []

    result = llm.run_turn(history, "SYSTEM", "This is Chris Doyle", fake_tool)

    assert result.reply == "Who am I speaking to?"
    assert len(seen) == 2
    assert seen[0]["body"]["reasoning_effort"] == "low"
    assert "reasoning_effort" not in seen[1]["body"]
    assert seen[1]["body"]["tools"], "the retry must keep the tools, they are the point"
    assert llm.reasoning_effort == ""  # remembered, so the next turn costs nothing
    assert history[-1] == {"role": "assistant", "content": "Who am I speaking to?"}


def test_openai_reraises_a_bad_request_that_is_not_about_reasoning_effort():
    bad = {"error": {"message": "Invalid value for 'model'", "type": "invalid_request_error"}}
    seen, http = recorder([(400, bad)])
    llm = OpenAILLM(client=openai.OpenAI(api_key="k", http_client=http, max_retries=0))
    try:
        llm.run_turn([], "SYSTEM", "hello", fake_tool)
    except openai.BadRequestError:
        pass
    else:
        raise AssertionError("an unrelated 400 must not be swallowed")
    assert len(seen) == 1, "no retry for an error we do not understand"


def test_openai_temperature_can_be_left_to_the_model():
    """OPENAI_TEMPERATURE=none omits the parameter rather than sending a value."""
    reply = {"id": "c1", "object": "chat.completion", "created": 1, "model": "gpt-5.4-mini",
             "choices": [{"index": 0, "finish_reason": "stop",
                          "message": {"role": "assistant", "content": "Right."}}]}
    seen, http = recorder([(200, reply)])
    llm = OpenAILLM(temperature=None,
                    client=openai.OpenAI(api_key="k", http_client=http, max_retries=0))

    llm.run_turn([], "SYSTEM", "hello", fake_tool)

    assert "temperature" not in seen[0]["body"]


def test_openai_speech_round_trip():
    seen, http = recorder([(200, {"text": "Possession on the 14th might be cancelled"}), (200, b"ID3fake-mp3")])
    client = openai.OpenAI(api_key="k", http_client=http, max_retries=0)
    stt = OpenAISTT(hint="rail project risk call", client=client)
    assert stt.transcribe(b"\x1aE\xdf\xa3....", "speech.webm", "audio/webm") == "Possession on the 14th might be cancelled"
    assert seen[0]["url"].endswith("/audio/transcriptions")
    assert b"gpt-4o-mini-transcribe" in seen[0]["raw"] and b'filename="speech.webm"' in seen[0]["raw"]

    tts = OpenAITTS(instructions="Calm risk manager", client=client)
    audio, mime = tts.synthesize("Hello there")
    assert audio == b"ID3fake-mp3" and mime == "audio/mpeg"
    assert seen[1]["body"]["model"] == "gpt-4o-mini-tts" and seen[1]["body"]["voice"] == "coral"
    assert seen[1]["body"]["instructions"] == "Calm risk manager"


# ---------------------------------------------------------------------------
# LiveKit Inference TTS (cloned voices)
#
# The SDK is an optional dependency, so every test here injects a fake engine shaped like
# livekit.agents.inference.TTS. That keeps pytest offline, free, and runnable in a venv
# that has never installed livekit-agents.
# ---------------------------------------------------------------------------

import sys
import wave

import pytest

from app.speech import LiveKitTTS


class FakeFrame:
    """Shaped like livekit.rtc.AudioFrame: .data is a memoryview of pcm_s16le."""

    def __init__(self, pcm: bytes, sample_rate: int = 24000, num_channels: int = 1):
        self.data = memoryview(pcm)
        self.sample_rate = sample_rate
        self.num_channels = num_channels


class FakeStream:
    def __init__(self, frames):
        self._frames = list(frames)
        self.closed = False

    def __aiter__(self):
        async def gen():
            for f in self._frames:
                yield type("Ev", (), {"frame": f})()
        return gen()

    async def aclose(self):
        self.closed = True


class FakeEngine:
    def __init__(self, frames):
        self._frames = frames
        self.text = None
        self.stream = None
        self.closed = False

    def synthesize(self, text):
        self.text = text
        self.stream = FakeStream(self._frames)
        return self.stream

    async def aclose(self):
        self.closed = True


def test_livekit_tts_wraps_streamed_pcm_in_a_wav_container():
    pcm_a, pcm_b = b"\x01\x00" * 240, b"\x02\x00" * 240
    engine = FakeEngine([FakeFrame(pcm_a), FakeFrame(pcm_b)])
    tts = LiveKitTTS(model="cartesia/sonic-3", voice="v_RT5PsNhXvMaB", engine=engine)

    audio, mime = tts.synthesize("Roughly how likely is that?")

    assert mime == "audio/wav"
    assert engine.text == "Roughly how likely is that?"
    with wave.open(io.BytesIO(audio)) as w:
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2          # pcm_s16le
        assert w.getframerate() == 24000
        assert w.readframes(w.getnframes()) == pcm_a + pcm_b


def test_livekit_tts_follows_the_frames_own_sample_rate():
    """The frames are authoritative: a model that returns 44.1kHz must not be labelled 24kHz."""
    engine = FakeEngine([FakeFrame(b"\x00\x00" * 100, sample_rate=44100, num_channels=2)])
    audio, _ = LiveKitTTS(sample_rate=24000, engine=engine).synthesize("hello")
    with wave.open(io.BytesIO(audio)) as w:
        assert w.getframerate() == 44100 and w.getnchannels() == 2


def test_livekit_tts_always_closes_the_stream_but_not_an_injected_engine():
    engine = FakeEngine([FakeFrame(b"\x00\x00" * 10)])
    LiveKitTTS(engine=engine).synthesize("hello")
    assert engine.stream.closed is True, "the websocket stream must be drained and closed"
    assert engine.closed is False, "an injected engine is the caller's to close"


def test_livekit_tts_skips_empty_text_without_calling_the_api():
    engine = FakeEngine([FakeFrame(b"\x00\x00")])
    assert LiveKitTTS(engine=engine).synthesize("   ") is None
    assert engine.text is None


def test_livekit_tts_returns_none_when_the_model_sends_no_audio():
    """agent._speak treats None as 'let the browser say it', which is the right fallback."""
    assert LiveKitTTS(engine=FakeEngine([])).synthesize("hello") is None


def test_livekit_tts_explains_how_to_install_the_sdk(monkeypatch):
    monkeypatch.setitem(sys.modules, "livekit.agents", None)
    with pytest.raises(RuntimeError, match="requirements-livekit.txt"):
        LiveKitTTS().synthesize("hello")


def test_livekit_tts_omits_voice_when_none_is_configured(monkeypatch):
    """No LIVEKIT_VOICE_ID must mean 'provider default', not voice=''."""
    captured = {}

    class FakeInference:
        @staticmethod
        def TTS(**kwargs):
            captured.update(kwargs)
            return FakeEngine([FakeFrame(b"\x00\x00" * 10)])

    monkeypatch.setitem(sys.modules, "livekit.agents",
                        type("M", (), {"inference": FakeInference})())
    LiveKitTTS(model="inworld/inworld-tts-2", voice="").synthesize("hello")
    assert "voice" not in captured
    assert captured["model"] == "inworld/inworld-tts-2" and captured["sample_rate"] == 24000

    captured.clear()
    LiveKitTTS(voice="v_abc123").synthesize("hello")
    assert captured["voice"] == "v_abc123"
