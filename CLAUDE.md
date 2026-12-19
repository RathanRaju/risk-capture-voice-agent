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
5. Text to speech: `app/speech.py` (OpenAI `gpt-4o-mini-tts`, a LiveKit cloned voice, or the browser's)

`app/agent.py` runs the steps for each turn and keeps one session per call. `app/main.py` is the FastAPI
app. Other modules:

- `app/quality.py`: the rubric
- `app/similarity.py`: keyword and synonym duplicate search
- `app/demo.py`: access code and spend caps for the public deployment
- `app/project.py`: packages, categories, people, 5×5 scales
- `app/db.py`: schema for `risks`, `mitigations`, `early_warnings` and the two history tables

### Public deployment gate (added 2026-12-12)

`app/demo.py` + `render.yaml`. The app is deployed free on Render as a public portfolio demo.

- **Only the three routes that reach a model are gated** (`/api/session`, `/api/chat`, `/api/voice`).
  Everything read-only stays open on purpose, so a visitor without the code still sees the register,
  the early warnings and the exports. Keep it that way when adding routes: gate it only if it spends
  money.
- `DEMO_ACCESS_CODE` stops crawlers; `DEMO_DAILY_TURNS` and `DEMO_SESSION_TURNS` are what actually
  protect the bill, because a demo code on a CV is public. The gate is off entirely unless at least
  one of the three is set, so local behaviour is unchanged.
- A wrong code is rejected **before** anything is counted, so guessing cannot drain the budget. There
  is a test for this; do not move the code check inside the counting block.
- A turn is reserved up front, not counted on success: a turn that fails halfway has still been paid
  for.
- Counters are in memory, per process, keyed by UTC date, and `DemoGuard` takes a `now_fn` for the
  same reason `RiskService` does. One worker only (`--workers 1` in `render.yaml`): sessions and
  counters both live in memory.
- `.python-version` pins 3.12. **Render defaults new services to 3.14**, which this project has never
  been tested on. Do not delete that file, and do not also set a `PYTHON_VERSION` env var: it
  outranks the file, so the file would stop working without any error to tell you.
- Free Render has no persistent disk and spins down after ~15 minutes. Survivable only because
  `_seed_if_empty` reseeds from the committed CSVs, so a cold start looks like a fresh demo rather
  than an empty one. Voice-captured risks are lost on restart.

### Early warning register (added 2026-12-12)

`early_warnings` + `early_warning_history` in `app/db.py`, `raise_early_warning` as the seventh LLM tool,
and a register on the dashboard at `/api/early-warnings`.

- **The agent records, it does not advise.** `raise_early_warning` writes down a notification the caller
  has agreed to give. It must never say whether a warning is required, what it entitles anyone to, or
  whether something is a compensation event. The prompt rule and the `contract-advice-request` eval
  both guard this; keep them in step if you touch either.
- The four matters in `early_warning_matters` (project.json) are NEC4 ECC clause 15.1: increase the
  total of the Prices, delay Completion, delay meeting a Key Date, impair the performance of the works
  in use. `_resolve_ew_effects` maps loose caller wording onto them and refuses anything else, returning
  the list so the model can retry. The agent must not invent a fifth.
- `response_due_date` is `early_warning_response_days` (7) after the notification: **the project's own
  target, not a contractual deadline.** Say so in any wording you add. The contract's one-week and
  two-week timings in clause 15.2 are about issuing the register and holding the first meeting, which
  this tool does not model.
- `risk_id` is optional: clause 15 does not need a register entry first. When it is set, the warning is
  written into the *risk's* history too and the `early_warning_candidate` flag follows.
- The notified matter is deliberately not in `EW_EDITABLE_FIELDS`. A notification that has been given is
  a record; correcting it means closing it and raising another.
- IDs are `EW-0001`. `_next_id` now derives the offset from the prefix length: a hardcoded `SUBSTR(id, 3)`
  reads `EW-0007` as `-0007`, which SQLite casts to -1, so the counter would never leave 0001.
- Spoken as "early warning 7", not "E W 7" (`spoken_ew_id`).
- The register starts **empty** on a fresh clone; there is no seed CSV. That keeps the tests able to
  assert exact IDs, and filling it is what the first live call is for.

### Risk score card and Light/Dark theme (added 2026-12-19)

- `RiskService.kpis()` adds `avg_risk_score`/`avg_risk_rating` and `max_risk_score`/`max_risk_rating`.
  The average is rated on the **unrounded** mean, so 14.96 stays Amber rather than rounding into Red.
- `RiskService.risk_profile()` → `/api/risk-profile` (open, read-only, not gated): the 5×5 likelihood ×
  impact grid with counts, plus the top five open risks by score. Impact is the higher of cost and time
  impact, the same rule as `Project.risk_score`, so a risk's square always agrees with its rating chip.
  Square colours come from the project's thresholds in `project.json`. Never hardcode 15/8 in the page.
- RAG colour is status meaning only, and never stands alone: tiles carry the rating word in a chip,
  squares print their score, and the split bar has a counted legend. Numbers stay in the ink colour.
- Theme: `:root` holds the light tokens. Dark is applied by `:root[data-theme="dark"]` (the visitor's
  choice) or by `prefers-color-scheme: dark` on `:root:not([data-theme="light"])` (the system setting).
  Keep the two dark blocks identical. A tiny script in `<head>` applies the saved choice
  (`localStorage.riskTheme`) before first paint. Storage failures are swallowed on purpose.

### LiveKit cloned voices (added 2026-12-12)

`LiveKitTTS` in `app/speech.py` lets the agent speak in a cloned voice. Things that are easy to get
wrong here:

- `livekit-agents` is an **optional** dependency (`requirements-livekit.txt`), lazy-imported exactly
  like `faster-whisper`. Never import it at module scope and never add it to `requirements.txt`:
  `pytest` must keep running in a venv that has never installed it.
- LiveKit streams `pcm_s16le` over a WebSocket. We drain the stream and wrap the PCM in a WAV
  container, because the pipeline is turn-based and the page wants one blob. Trust the **frame's**
  `sample_rate` and `num_channels`, not the configured ones.
- A fresh engine is built per call on purpose. The SDK's HTTP session binds to the event loop that
  created it, and each turn runs its own `asyncio.run`, so a cached engine dies on the second call.
  If you ever cache it, you must also pin a background event loop for the process. For the same
  reason `synthesize` calls `asyncio.run`, which only works because the FastAPI routes are sync
  (`def`, so they run in a threadpool). Making those routes `async def` would break it.
- Custom voices need a paid LiveKit Cloud plan (Ship or higher). `_check_keys` warns when the key,
  secret or voice id is missing rather than failing at the first spoken reply.

Providers are chosen automatically from the keys in `.env`. Override them with `STT_PROVIDER`,
`LLM_PROVIDER`, `TTS_PROVIDER` and the model variables (see `.env.example`). Setting `LIVEKIT_VOICE_ID`
alongside a LiveKit key selects `TTS_PROVIDER=livekit` on its own, since you only set a voice id on purpose.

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
- **`OPENAI_REASONING_EFFORT` must stay `none`.** This agent sends function tools on every single
  request, and `/v1/chat/completions` rejects tools alongside any other effort: *"Function tools with
  reasoning_effort are not supported for gpt-5.4-mini"*. Found on the first live call (2026-12-12),
  not by any test, because the tests had only ever asserted the request *shape*. `OpenAILLM._create`
  now drops the parameter and retries once when a 400 names it, which also covers models with no
  reasoning mode at all (gpt-4o rejects it outright). The real escape from the limit is `/v1/responses`,
  which is a rewrite of the OpenAI loop, not a setting — see Next steps.
- **The greeting is an example, not just a greeting.** `prompts.py` quotes `data/project.json`'s
  `greeting` verbatim into the system prompt as what the caller has already heard, so whatever it
  does, the model imitates. It used to ask "Who am I speaking to, and which package are you working
  on?" and the model duly asked compound questions back, against the prompt's own one-question rule.
  Fixed 2026-12-12 in all three places: the greeting, call step 1, and the rule itself.
  `test_the_greeting_obeys_the_rule_it_teaches` runs the greeting through the eval style checker so
  it cannot drift again.
- **Style warnings catch meaning, not punctuation.** `run_evals.style_warnings` counted `?` and so
  scored "Which part of Track are you on, and what is the risk?" as a single question. It now also
  looks inside one question for a second interrogative clause on an "and" or an "or". Worth
  remembering when adding any style rule: the model fails these in ways the obvious regex misses.
- **The eval suite is a pacing instrument, not just a scoreboard.** The first live baseline
  (2026-12-13, 11/19) failed eight conversations for one reason: the agent asked "Which package are
  you on?" even when the caller had just said it, burning turn one so the fixture's later turns never
  landed. Fixing that took redundant openings from 11/19 to 0/19 but left the score at 11/19, because
  reaching further into each conversation exposed a different bug. Judge a prompt change by the
  behaviour you targeted as well as the headline count; the two move independently.
- **Two different things make eval runs move: sampling, and the register filling up.** Five runs at
  the sampling default scored 11, 11, 13, 15, 14 of 19. `OpenAILLM` now sends `temperature=0`
  (`OPENAI_TEMPERATURE` to override), measured first: five identical requests at the default gave
  three different replies and two different tool choices, and at 0 gave one of each. The Anthropic
  SDK has no temperature parameter - the effort in `output_config` is its equivalent - so that path
  is deliberately left alone. The second cause is state: `--repeat N` shares one register across
  passes, so later passes meet the risks earlier ones created. On 2026-12-13 all nine conversations
  that moved across three passes degraded in order (six `P..`, three `PP.`) with no random pattern at
  all, which is state drift, not noise. Compare two prompts with a fresh `DB_PATH` per pass; see
  `evals/README.md`. With both fixed - `temperature=0` and a fresh register per pass - three
  independent passes agreed on **16 of 19** and scored 13, 14, 13, against 12 of 19 moving at the
  sampling default. That is the measurement to trust. It left four conversations
  (`caller-knows-little`, `vague-effect`, `owner-is-tbc`, `two-risks-at-once`) failing identically
  every pass, which made them fixable; all four were fixed on 2026-12-13 and three passes now score
  18, 18, 19 with 17 of 19 stable. **One source of movement is ours, not the model's:** `prompts.py`
  injects the current time and a two-week calendar, so passes minutes apart get different prompts.
  `FREEZE_NOW` (2026-12-13) fixes that: one setting, because `agent.py` builds the prompt from
  `service.now()`, so the one-clock rule carries it to the model as well as the rubric. **It was then
  measured and it does not help.** Three frozen passes gave 15, 16, 17 with 15 of 19 identical,
  against 18, 18, 19 and 17 of 19 identical on the live clock - no better determinism, so the clock
  was never the dominant source of movement. Keep the setting for reproducing a run from another day
  against an old baseline, which is real, and do not reach for it to make the suite quieter.
- **A duplicate is the same event, not the same place.** The keyword matcher returns anything with
  shared words, and the prompt used to treat whatever came back as "a close match", then ask twice
  when the answer did not settle it. That burned turn two in three separate conversations. Step 3 now
  says most results are not duplicates, only raise one for the same event, say nothing when nothing
  matches, and ask once. If you ever loosen this, check `early-warning-raised`: that fixture asserts a
  genuine match against R-0035, and a sloppier matcher used to "pass" it for the wrong reason.
- **A higher score can be a worse agent.** Telling the model that "just log what you have" is the yes
  to the read-back read as a general licence: it created risks on turn two having asked nothing.
  Scores went 14,14,13 -> 16,15,16 while average quality on created risks fell 100 -> 89, because the
  register was filling with entries nobody can act on. Reverting that one line gave 19,17,18. Read
  `risks_created` and `avg_quality_of_created` next to `passed`, every time. Conversely, quality
  below 100 is not automatically bad: once stalled conversations start reaching `create_risk`,
  `caller-knows-little` logs a deliberately thin risk and pulls the average down honestly.
- **`caller-knows-little` is borderline, not fixed.** It passed three of three on one set of passes
  and none of three on the next, with no code change between them. The conversation sits exactly on
  the tension between step 6's read-back ("wait for a clear yes") and the caller saying "just log what
  you have got": the agent answers "I can do that, but I still need one short read-back from you
  first". Resolving that tension in the prompt is what broke the whole flow once already (see above),
  so do it narrowly, scoped to a caller who has already been asked and is declining, and measure the
  early warning fixtures and `avg_quality_of_created` before believing any gain.
- **Never make a fixture pass by widening its assertion.** Three fixtures failed on 2026-12-13
  because they were too short to reach the behaviour their own `why` field describes, so they got
  more caller turns with the assertions untouched. When the agent is right and the fixture cannot
  see it, fix the harness: `/can't find/` never matched the model's "can’t find", which cost three
  runs of a real pass. `run_evals.plain()` now flattens typographic punctuation on both sides.
- **One clock.** `RiskService.now` / `.today()` is the only source of "now" in the register. `score_risk`
  takes `today` as a required keyword argument rather than reading `date.today()`, so the rubric and the
  service can never disagree about what is overdue (fixed 2026-12-12; before that a mitigation due
  2026-12-01 was flagged past due while the service still saw it 23 days out). Anything new that needs
  today's date takes it as an argument too.
- Add or update tests in `tests/` with every change. Tests freeze "now" at 2026-11-08 and use the
  committed seed CSVs. LLM and speech calls are faked, and SDK request shapes are checked against a mock
  HTTP transport.
- `tests/` must stay offline and free: no API keys, no network, no live model. Anything that needs a real
  model belongs in `evals/`, which is run by hand. `tests/test_evals.py` covers the eval harness itself
  (fixture validity, the assertion engine, the style checks) without running a single conversation.

## Status (as of 2026-12-12)

- Built in November 2026. **117 tests pass** on Python 3.12 (27 at first commit; the evals harness,
  LiveKitTTS and the first live call's findings added the rest). The suite needs no keys, no network and no optional dependencies: it is
  verified to pass with `livekit` blocked from importing.
- Under git since 2026-12-05 (`main`, repo-local `user.name`/`user.email`).
- **Public on GitHub since 2026-12-12:** https://github.com/RathanRaju/risk-capture-voice-agent
  Before any push, check nothing sensitive is staged: `.env` and `data/risk_register.db` are gitignored and
  have never been committed. The repo is public, so treat every commit as published — and keep to the
  synthetic-data rule above, which now matters for real.
- **Deployed and spoken to for the first time on 2026-12-12**, at
  https://risk-capture-voice-agent.onrender.com. STT, TTS and the register all worked on the first
  real call; the LLM step did not, because of the `reasoning_effort` limit above. Two graceful
  degradations fired in production unprompted and held: a TTS 429 (no credits) still returned a 200,
  and the LLM 400 produced the spoken fallback instead of a broken call.
- **Still not run with a real microphone**, and `.env` exists but has no keys, so the health
  endpoint reports `LLM_PROVIDER is openai but OPENAI_API_KEY is not set`. First job: paste a key, make
  real calls, then tune `app/prompts.py` and the tool descriptions based on what the model actually does.
  Two pieces of this repo have therefore never run for real: the eval harness (only ever run against a
  stub server) and `LiveKitTTS` (only ever run against a fake engine). Treat their first live run as a
  test of themselves, not just of the agent.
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
1. First live calls and prompt tuning. **The harness is built** (2026-12-12): 19 scripted conversations
   in `evals/conversations.json`, driven through `/api/chat` by `evals/run_evals.py`. It has never been
   run against a live model — only against a stub — so its first real run is also its first test.
   Loop: run, keep the report, change one thing in `app/prompts.py`, re-run with `--baseline`.
   See `evals/README.md`.
2. Run the evals with the cloned voice configured. `LiveKitTTS` is unit-tested against a fake
   engine but has **never spoken a word through the real LiveKit API**, so the first live call is
   also its first real test. Check the WAV plays in the browser and listen for the sample rate
   being wrong (chipmunk or slow-motion speech means the frame rate is not what we assumed).
3. ~~NEC early warning register.~~ **Done 2026-12-12** (see above). Not yet exercised by a live model:
   three eval conversations cover it (`early-warning-raised`, `early-warning-declined`,
   `early-warning-no-register-entry`) and have only ever run against a stub.
4. Embeddings for duplicate search. Compare against the keyword matcher on labelled duplicate pairs and
   write up the results.
5. Power BI report on the CSV exports, and later a Microsoft Fabric Lakehouse.
6. Phone line and streaming. Twilio Media Streams reusing `VoiceAgent` is the pencilled-in route, but
   now that LiveKit is already in the stack it is worth comparing: LiveKit Agents does telephony,
   streaming and barge-in together, and the cloned voice would come along for free. That is a rewrite
   of `agent.py` around `AgentSession`, not an addition, so decide it deliberately.
