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
# Needs Python 3.10+; macOS system python3 is 3.9 and will NOT work (see Environment decisions)
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt   # requirements-local.txt adds offline Whisper STT
cp .env.example .env                       # add OPENAI_API_KEY and/or ANTHROPIC_API_KEY
.venv/bin/uvicorn app.main:app --reload    # test console at http://localhost:8000
.venv/bin/python chat_cli.py               # text-only chat in the terminal (no mic)
.venv/bin/python -m pytest -q              # no API keys or network needed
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
- `tests/` must stay offline and free: no API keys, no network, no live model. Anything that needs a real
  model belongs in `evals/`, which is run by hand. `tests/test_evals.py` covers the eval harness itself
  (fixture validity, the assertion engine, the style checks) without running a single conversation.

## Status (as of 2026-12-05)

- Built in November 2026. **27 tests pass** on Python 3.12.
- Under git since 2026-12-05 (`main`, repo-local `user.name`/`user.email`).
- **Public on GitHub since 2026-12-12:** https://github.com/RathanRaju/risk-capture-voice-agent
  Before any push, check nothing sensitive is staged: `.env` and `data/risk_register.db` are gitignored and
  have never been committed. The repo is public, so treat every commit as published — and keep to the
  synthetic-data rule above, which now matters for real.
- **Not yet run with live API keys or a real microphone.** `.env` exists but has no keys, so the health
  endpoint reports `LLM_PROVIDER is openai but OPENAI_API_KEY is not set`. First job: paste a key, make
  real calls, then tune `app/prompts.py` and the tool descriptions based on what the model actually does.
- The seed CSVs were generated as of 2026-11-08, so some proximity and due dates are now in the past. Run
  the generator with today's date for a fresher demo, then delete `data/risk_register.db` to reseed.
  (Seeded register today: 43 open risks, average quality 84.7, 23 overdue actions, 18 past proximity.)

## Environment decisions (2026-12-05)

- **Python 3.12 via `uv`, not the system Python.** macOS ships 3.9.6, which cannot run this project:
  FastAPI evaluates route annotations like `package: str | None` at runtime, and PEP 604 unions fail on
  3.9 even with `from __future__ import annotations`. The venv is a uv-managed CPython 3.12:
  `uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt`.
  The system Python was left untouched. Plain `python3 -m venv` as in the README will NOT work here.
- **`.env.example` was missing** even though README.md and CLAUDE.md both told you to `cp .env.example .env`.
  Written from `app/config.py`, listing both keys and every provider/model/path override.
- **`.gitignore` added** so `.env`, `data/risk_register.db`, `.venv/` and `__pycache__/` stay out of the repo.

## Known gaps and small to-dos

- `quality.py` uses `date.today()` for the past-due warning, while the service uses its own clock
  (`RiskService.now`). Pass the service date into `score_risk` for consistency.
- Editing `.env` does not restart the server: `uvicorn --reload` watches `.py` files only. After pasting a
  key, restart uvicorn (or touch `app/main.py`) before the new provider is picked up.
- Watch for more lazy-property-vs-`getattr` traps like the `/api/health` one fixed on 2026-12-05: reporting
  code that probes a provider attribute can trigger a model load. Report cheap attributes only.
- Duplicate search is keyword-based. Good enough for the demo, but it misses paraphrases with no shared
  words.
- Turns run in sequence (record → STT → LLM → TTS), so expect a pause of a couple of seconds per reply.
  There's no streaming or barge-in yet.

## Next steps (in rough order)

0. **Paste an API key into `.env` and restart uvicorn.** Everything below waits on this. `OPENAI_API_KEY`
   alone gives the full voice loop (OpenAI STT + LLM + TTS); `ANTHROPIC_API_KEY` alone gives Claude for the
   LLM but needs `pip install -r requirements-local.txt` for Whisper STT and falls back to the browser voice.
1. First live calls and prompt tuning. **The harness is built** (2026-12-12): 16 scripted conversations
   in `evals/conversations.json`, driven through `/api/chat` by `evals/run_evals.py`. It has never been
   run against a live model — only against a stub — so its first real run is also its first test.
   Loop: run, keep the report, change one thing in `app/prompts.py`, re-run with `--baseline`.
   See `evals/README.md`.
2. NEC early warning register: an `early_warnings` table, a `raise_early_warning` tool, deadlines, and
   links to risks.
3. Embeddings for duplicate search. Compare against the keyword matcher on labelled duplicate pairs and
   write up the results.
4. Power BI report on the CSV exports, and later a Microsoft Fabric Lakehouse.
5. Phone line through Twilio Media Streams, reusing `VoiceAgent`. Then lower latency with streaming.
