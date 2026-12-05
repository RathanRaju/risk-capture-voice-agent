"""Check the real Anthropic / OpenAI SDK code paths against a fake HTTP server (no network, no cost).

These prove the tool-use loop sends correctly shaped requests and parses real SDK response objects.
"""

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
    assert first["reasoning_effort"] == "low"
    assert first["tools"][0]["function"]["name"] == "search_risks"
    assert second["messages"][-1]["role"] == "tool" and second["messages"][-1]["tool_call_id"] == "call_1"
    assert history[-1] == {"role": "assistant", "content": "That one's already on the register as R 46."}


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
