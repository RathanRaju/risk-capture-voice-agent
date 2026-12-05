"""Talk to the risk agent by typing in the terminal (steps 3 and 4 only, no microphone or speakers).

    python chat_cli.py

Risks are saved to the same SQLite register as the web app.
"""

from app.config import load_settings
from app.main import build_agent


def main() -> None:
    agent = build_agent(load_settings())
    start = agent.start_session(speak=False)
    print(f"[LLM: {agent.llm.name} / {getattr(agent.llm, 'model', '')}]  type 'quit' to exit\n")
    print(f"Agent: {start['reply']}")
    while True:
        try:
            text = input("You:   ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in {"quit", "exit"}:
            break
        if not text:
            continue
        out = agent.handle_text(start["session_id"], text)
        for call in out["tool_calls"]:
            o = call["output"]
            brief = {k: o[k] for k in ("ok", "quality_score", "rating", "count", "error", "message") if k in o}
            if "risk" in o:
                brief["risk_id"] = o["risk"]["risk_id"]
            print(f"   ↳ {call['name']} -> {brief}")
        print(f"Agent: {out['reply']}   ({out['timings'].get('think_ms', 0)} ms)")


if __name__ == "__main__":
    main()
