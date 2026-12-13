"""LLM providers (steps 3 and 4: understand the request, call the right tool).

Each provider runs the classic tool-use loop for one caller turn:

    caller text -> LLM -> (tool call -> run tool -> result back to LLM)* -> final spoken reply

History is kept in each provider's own message format and only updated when a
turn finishes, so a failed API call never leaves the conversation half-written.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from .tools import TOOLS

log = logging.getLogger(__name__)

ToolRunner = Callable[[str, dict], dict]

FALLBACK_REPLY = "Sorry, I'm having trouble with that right now. Could you say it again, or would you like a call back from the team?"


@dataclass
class ToolCall:
    name: str
    input: dict
    output: dict
    ms: int


@dataclass
class TurnResult:
    reply: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    llm_ms: int = 0          # time spent waiting on the model
    tool_ms: int = 0         # time spent running tools


class LLMProvider(Protocol):
    name: str

    def run_turn(self, history: list, system: str, user_text: str, run_tool: ToolRunner) -> TurnResult: ...


def _run_tool_timed(run_tool: ToolRunner, name: str, args: dict) -> tuple[dict, int]:
    t0 = time.perf_counter()
    out = run_tool(name, args)
    return out, int((time.perf_counter() - t0) * 1000)


# ---------------------------------------------------------------------------
# Anthropic (Claude)
# ---------------------------------------------------------------------------

class AnthropicLLM:
    name = "anthropic"

    def __init__(self, model: str = "claude-haiku-5-5", effort: str = "low", max_steps: int = 6,
                 max_tokens: int = 2048, client: Any = None):
        self.model = model
        self.effort = effort
        self.max_steps = max_steps
        self.max_tokens = max_tokens
        self._client = client
        self.tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                      for t in TOOLS]

    @property
    def client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        return self._client

    def run_turn(self, history: list, system: str, user_text: str, run_tool: ToolRunner) -> TurnResult:
        working = list(history) + [{"role": "user", "content": user_text}]
        result = TurnResult(reply="")

        for _ in range(self.max_steps):
            # No temperature here: this SDK's Messages.create() does not take one, the effort
            # in output_config is the equivalent knob. OpenAILLM does take one; see there.
            kwargs = dict(model=self.model, max_tokens=self.max_tokens, system=system,
                          tools=self.tools, messages=working)
            if self.effort:
                kwargs["output_config"] = {"effort": self.effort}
            t0 = time.perf_counter()
            resp = self.client.messages.create(**kwargs)
            result.llm_ms += int((time.perf_counter() - t0) * 1000)

            # Keep the whole assistant message (including any thinking blocks) for the next request.
            working.append({"role": "assistant", "content": resp.content})

            tool_uses = [b for b in resp.content if b.type == "tool_use"]
            if resp.stop_reason == "tool_use" and tool_uses:
                tool_results = []
                for block in tool_uses:
                    args = dict(block.input or {})
                    out, ms = _run_tool_timed(run_tool, block.name, args)
                    result.tool_calls.append(ToolCall(block.name, args, out, ms))
                    result.tool_ms += ms
                    tool_results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out)})
                working.append({"role": "user", "content": tool_results})
                continue

            text = " ".join(b.text.strip() for b in resp.content if b.type == "text" and b.text.strip())
            if resp.stop_reason not in ("end_turn", "stop_sequence") or not text:
                log.warning("Unexpected stop_reason=%s text=%r", resp.stop_reason, text)
            result.reply = text or FALLBACK_REPLY
            history[:] = working
            return result

        log.warning("Tool loop hit max_steps=%s", self.max_steps)
        result.reply = FALLBACK_REPLY
        return result


# ---------------------------------------------------------------------------
# OpenAI (Chat Completions with function calling)
# ---------------------------------------------------------------------------

class OpenAILLM:
    name = "openai"

    def __init__(self, model: str = "gpt-5.4-mini", reasoning_effort: str = "none", max_steps: int = 6,
                 temperature: float | None = 0.0, client: Any = None):
        self.model = model
        self.reasoning_effort = reasoning_effort
        # Default 0 so the same call gives the same answer. This agent fills in a register; it is
        # not writing prose, and reproducibility is worth more than variety of phrasing. It is also
        # what makes the evals mean anything: at the sampling default, five identical requests gave
        # three different replies and two different tool choices, which is wider than any prompt
        # change we measured. Set OPENAI_TEMPERATURE to loosen it.
        self.temperature = temperature
        self.max_steps = max_steps
        self._client = client
        self.tools = [{"type": "function",
                       "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
                      for t in TOOLS]

    @property
    def client(self):
        if self._client is None:
            import openai
            self._client = openai.OpenAI()  # reads OPENAI_API_KEY
        return self._client

    def _create(self, kwargs: dict):
        """Send one chat-completions request, dropping reasoning_effort if the model refuses it.

        Reasoning models reject the parameter when function tools are present too ("Function tools
        with reasoning_effort are not supported for gpt-5.4-mini in /v1/chat/completions"), and
        models with no reasoning mode reject it outright. Both are 400s that name the parameter and
        both are cured by leaving it off, so drop it and carry on rather than losing the caller's
        turn. Cleared on the instance as well, so it costs one wasted round trip per process and
        not one per turn. This is why the default effort is "none": the common path never pays it.
        """
        import openai
        try:
            return self.client.chat.completions.create(**kwargs)
        except openai.BadRequestError as e:
            if "reasoning_effort" not in kwargs or "reasoning_effort" not in str(e):
                raise
            log.warning("%s rejected reasoning_effort=%r alongside function tools; retrying "
                        "without it. %s", self.model, kwargs["reasoning_effort"], e)
            self.reasoning_effort = ""
            kwargs.pop("reasoning_effort")
            return self.client.chat.completions.create(**kwargs)

    def run_turn(self, history: list, system: str, user_text: str, run_tool: ToolRunner) -> TurnResult:
        working = list(history) + [{"role": "user", "content": user_text}]
        result = TurnResult(reply="")

        for _ in range(self.max_steps):
            kwargs = dict(model=self.model, messages=[{"role": "system", "content": system}] + working,
                          tools=self.tools)
            if self.temperature is not None:
                kwargs["temperature"] = self.temperature
            if self.reasoning_effort:
                kwargs["reasoning_effort"] = self.reasoning_effort
            t0 = time.perf_counter()
            resp = self._create(kwargs)
            result.llm_ms += int((time.perf_counter() - t0) * 1000)
            msg = resp.choices[0].message
            calls = [tc for tc in (msg.tool_calls or []) if getattr(tc, "type", "function") == "function"]

            if calls:
                working.append({
                    "role": "assistant",
                    "content": msg.content or None,
                    "tool_calls": [{"id": tc.id, "type": "function",
                                    "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                                   for tc in calls],
                })
                for tc in calls:
                    try:
                        args = json.loads(tc.function.arguments or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    out, ms = _run_tool_timed(run_tool, tc.function.name, args)
                    result.tool_calls.append(ToolCall(tc.function.name, args, out, ms))
                    result.tool_ms += ms
                    working.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(out)})
                continue

            text = (msg.content or "").strip()
            working.append({"role": "assistant", "content": text})
            result.reply = text or FALLBACK_REPLY
            history[:] = working
            return result

        log.warning("Tool loop hit max_steps=%s", self.max_steps)
        result.reply = FALLBACK_REPLY
        return result
