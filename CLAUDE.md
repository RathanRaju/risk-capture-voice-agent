# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this is

A voice AI agent that captures construction project risks in conversation. An engineer describes a risk
out loud. The agent asks follow-up questions one at a time, shapes the answers into cause → event → effect,
checks the register for duplicates, scores the entry with a 100-point quality rubric, and saves it to a
Risk Register and Mitigation Register in SQLite. CSV exports feed Power BI.

It's a portfolio project for project controls and data roles. **All data is synthetic.** The
"Northbridge Rail Upgrade" is fictional. Never add real project, client or employer data.

## Commands

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt            # requirements-local.txt adds offline Whisper STT
cp .env.example .env                       # add OPENAI_API_KEY and/or ANTHROPIC_API_KEY
uvicorn app.main:app --reload              # test console at http://localhost:8000
python chat_cli.py                         # text-only chat in the terminal (no mic)
pytest -q                                  # no API keys or network needed
python scripts/generate_synthetic_register.py   # rebuild seed CSVs, then delete data/risk_register.db
```

## Architecture (the 5-step pipeline)

1. Caller speaks: `static/index.html` records push-to-talk audio and posts it to `/api/voice`
2. Speech to text: `app/speech.py` (OpenAI `gpt-4o-mini-transcribe` or local faster-whisper)
3. LLM understands: `app/llm.py` (tool-use loop for Claude or OpenAI) plus `app/prompts.py` (interview style)
4. Agent calls tools: `app/tools.py` (definitions and dispatcher) → `app/risk.py` (register logic) → SQLite
5. Text to speech: `app/speech.py` (OpenAI `gpt-4o-mini-tts` or the browser's built-in voice)

`app/agent.py` runs the steps for each turn and keeps one session per call. `app/main.py` is the FastAPI
app. Other modules:

- `app/quality.py`: the rubric
- `app/similarity.py`: keyword and synonym duplicate search
- `app/project.py`: packages, categories, people, 5×5 scales
- `app/db.py`: schema for `risks`, `mitigations` and `risk_history`

Providers are chosen automatically from the keys in `.env`. Override them with `STT_PROVIDER`,
`LLM_PROVIDER`, `TTS_PROVIDER` and the model variables (see `.env.example`).

## Conventions

- Service methods in `app/risk.py` return JSON-friendly dicts (`{"ok": False, "error": code, "message": ...}`
  on failure) and never raise to the LLM. `ToolExecutor` catches anything unexpected.
- Keep the quality rubric deterministic and explainable. Each rule has points and a follow-up question
  (the `tip`). If you change the rubric, update the rubric table in README.md.
- Prompt output is spoken aloud: short sentences, one question at a time, no markdown or symbols, British
  English.
- The agent must not give contract or legal advice. It only flags possible NEC early warnings. The
  emergency guard in the prompt (stop and follow site procedures) stays.
- Every change to a risk goes through `_history()` so the audit trail stays complete.
- Add or update tests in `tests/` with every change. Tests freeze "now" at 2026-11-08 and use the
  committed seed CSVs. LLM and speech calls are faked, and SDK request shapes are checked against a mock
  HTTP transport.

## Status (as of December 2026)

- Built in November 2026. 26 tests pass.
- **Not yet run with live API keys or a real microphone.** First job: make real calls, then tune
  `app/prompts.py` and the tool descriptions based on what the model actually does.
- The seed CSVs were generated as of 2026-11-08, so some proximity and due dates are now in the past. Run
  the generator with today's date for a fresher demo, then delete `data/risk_register.db` to reseed.

## Known gaps and small to-dos

- `quality.py` uses `date.today()` for the past-due warning, while the service uses its own clock
  (`RiskService.now`). Pass the service date into `score_risk` for consistency.
- Duplicate search is keyword-based. Good enough for the demo, but it misses paraphrases with no shared
  words.
- Turns run in sequence (record → STT → LLM → TTS), so expect a pause of a couple of seconds per reply.
  There's no streaming or barge-in yet.

## Next steps (in rough order)

1. First live calls and prompt tuning. Write 10 to 20 scripted test conversations and run them through
   `/api/chat`.
2. NEC early warning register: an `early_warnings` table, a `raise_early_warning` tool, deadlines, and
   links to risks.
3. Embeddings for duplicate search. Compare against the keyword matcher on labelled duplicate pairs and
   write up the results.
4. Power BI report on the CSV exports, and later a Microsoft Fabric Lakehouse.
5. Phone line through Twilio Media Streams, reusing `VoiceAgent`. Then lower latency with streaming.
