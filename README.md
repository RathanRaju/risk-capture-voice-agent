# Risk Capture Voice Agent

An engineer describes a risk out loud, in their own words. A voice AI agent asks the follow-up questions a
good risk manager would ask. It turns the answers into a well-formed **cause → event → effect** risk, checks
the register for duplicates, scores the entry against a **quality rubric**, and saves it to the Risk Register
and Mitigation Register. The registers export straight to Power BI.

Why it's useful: most registers suffer from poor entries made at source. Typical problems are "Lack of
resources" written as a risk, effects like "Delays", owners like "TBC", and mitigations with no owner or
date. This agent fixes quality at the point of capture instead of chasing it later.

> All project data is **synthetic**. The "Northbridge Rail Upgrade" is fictional and not based on any real
> programme.

```
 1. Engineer speaks ─▶ 2. Speech to text ─▶ 3. LLM understands ─▶ 4. Agent calls tools ─▶ 5. Text to speech
    (browser mic)        app/speech.py        app/llm.py            search_risks             app/speech.py
                                              app/prompts.py        check_risk_quality
                                                                    create_risk / update_risk / add_mitigation
                                                                    → app/risk.py → SQLite → CSV → Power BI
```

## Quick start (Mac)

You need Python 3.10+ and at least one API key (OpenAI and/or Anthropic).

```bash
cd risk-capture-voice-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # paste your key(s) into .env
uvicorn app.main:app --reload
```

Open **http://localhost:8000** in Chrome and press **Start call**. Tap the mic (or press Space) to talk, and
tap again to send. On first run the app loads the synthetic register (48 risks, 55 mitigation actions)
into `data/risk_register.db`.

On Windows, use `python -m venv .venv` and `.venv\Scripts\activate` instead.

| Keys in `.env` | Speech to text | LLM | Text to speech |
|---|---|---|---|
| `OPENAI_API_KEY` only | OpenAI `gpt-4o-mini-transcribe` | OpenAI `gpt-5.4-mini` | OpenAI `gpt-4o-mini-tts` |
| `ANTHROPIC_API_KEY` only | Local Whisper (`pip install -r requirements-local.txt`) | Claude `claude-haiku-5-5` | Browser voice |
| Both | OpenAI | Claude | OpenAI |

### Speaking in your own voice (optional)

The agent can reply in a cloned voice, including your own. Clone it in the
[LiveKit Cloud](https://cloud.livekit.io) dashboard under **Voices → Custom voices**: upload or record
about ten seconds and it returns a voice id like `v_RT5PsNhXvMaB`. Then:

```bash
pip install -r requirements-livekit.txt
```

```bash
# in .env
LIVEKIT_API_KEY=...
LIVEKIT_API_SECRET=...
LIVEKIT_VOICE_ID=v_RT5PsNhXvMaB
```

Setting a voice id selects LiveKit for text-to-speech automatically; speech-to-text and the LLM are
unchanged. Custom voices need a paid LiveKit Cloud plan. If LiveKit fails mid-call the reply still
arrives and the page falls back to the browser voice, so a cloning outage costs you the audio, never
the conversation. Only clone a voice you have the right to use.

## Demo script

| Say this | What should happen |
|---|---|
| "Hi, it's Liam on electrification. We might hit buried cables when we pile the OLE foundations at Bridge NB22 next month." | It searches the register and finds a similar risk at another location (R-0010). It asks if yours is new, then asks for the cause, effect and scores one at a time. |
| "The risk is lack of resources." | It explains that this is a cause and asks what could happen because of it. |
| "We'll be flooded out at Carr Brook culvert." | It finds the existing flooding risk and offers to update it rather than create a duplicate. |
| "Risk 23, the likelihood has gone up to likely." | It reads the risk back, confirms, updates it, and logs who changed it and why. |
| "Someone's just hit a cable and there's smoke." | It stops and tells you to follow site emergency procedures. This tool is not for emergencies. |

The **Live risk draft** card shows the risk taking shape, with its rating and a rubric breakdown. The
register highlights new entries, and you can click any row for its cause, event, effect, mitigations and
change history.

## Quality rubric (out of 100)

Implemented in `app/quality.py`. The rules are deterministic, so every point can be explained.

| Rule | Points |
|---|---|
| Cause stated | 15 |
| Risk event stated | 15 |
| Effect stated | 15 |
| Effect is specific or quantified (weeks, £, milestone…) | 10 |
| Named owner (not "TBC" or a team) | 10 |
| Likelihood and at least one impact scored | 10 |
| Proximity date | 5 |
| Mitigation with action, owner and due date (7 if action only) | 15 |
| Package and category | 5 |

Grades: Good is 80 or more, Fair is 60 to 79, Poor is below 60. The rubric also warns about events that
read like causes ("lack of…"), cause and event being the same, and past due dates.

Risk score = likelihood × the higher of cost and time impact, on a 5×5 matrix. 15 or more is Red, 8 to
14 is Amber, and below 8 is Green. You can change the scales, thresholds, packages and people in
`data/project.json`.

## Hosting it

Deployed free on [Render](https://render.com) from `render.yaml`. Two things make that safe and
cheap, and they are worth understanding before you copy it.

**Every spoken turn spends the owner's API credit.** So the three routes that reach a model
(`/api/session`, `/api/chat`, `/api/voice`) are gated, and nothing else is. The register, the early
warning register, the KPIs and the CSV exports stay open to everyone, because serving those costs
nothing — someone without the code still sees the whole project.

| Variable | What it does |
| --- | --- |
| `DEMO_ACCESS_CODE` | Needed to talk to the agent. Keeps crawlers out; not a secret once it is on your CV |
| `DEMO_DAILY_TURNS` | Hard cap for everyone per day, UTC. **This is what protects the bill** |
| `DEMO_SESSION_TURNS` | Cap per call, so one visitor cannot eat the day |

Set the caps even if you skip the code. A code shared publicly is public; the caps still hold, and a
wrong code is rejected before anything is counted, so guessing costs nothing. When the budget runs
out the agent stops and the register stays up, with the reason on screen.

**Free tier trade-offs.** Free Render web services have no persistent disk and spin down after about
15 minutes idle, taking roughly a minute to wake. Neither hurts much here: `RiskService` reseeds from
the committed CSVs whenever the database is empty, so a cold start gives a clean register rather than
an empty one. You lose risks captured by voice since the last restart. Move to a paid instance with a
disk when that starts to matter.

### Deploying

1. Push to GitHub (already done if you cloned this).
2. In Render, **New → Blueprint**, point it at the repo. It reads `render.yaml`.
3. Render prompts for the two values marked `sync: false`: `OPENAI_API_KEY` and `DEMO_ACCESS_CODE`.
   Enter them there. They are never committed.
4. Wait for the first build, then open the URL. The page asks for the code the first time you press
   **Start call** and keeps it for the tab.

`.python-version` pins 3.12. Do not remove it: Render now defaults new services to 3.14, which this
project has never been tested on. Do not add a `PYTHON_VERSION` environment variable either — it
silently outranks the file, so you would end up with two pins and one of them quietly doing nothing.

Render re-prompts for `sync: false` values only when the Blueprint is first created. After that it
ignores them, so change a key or the access code in the service's **Environment** tab, not here.

The microphone needs HTTPS, which Render provides. That is also why you cannot demo the voice loop by
sharing a plain `http://` address of your laptop — browsers only allow microphone access on a secure
origin (`localhost` excepted).

## Early warning register

Beyond scoring risks, the agent can record an NEC early warning. If the caller describes something that
could increase the total of the Prices, delay Completion, delay a Key Date, or impair the performance of
the works in use, the agent says it may be worth giving an early warning and asks whether to give one
now. Only if the caller agrees does it call `raise_early_warning`.

What gets recorded: the matter in the caller's own words, which of those four it could cause, who gave it,
who it went to (the Project Manager by default), the date, and the related risk when there is one. An
early warning does not need a register entry first, so `risk_id` is optional. When it is set, the warning
appears on the risk and in the risk's audit trail, and the register flag follows.

`response_due_date` is seven days after the notification. That is this project's own target for picking
the warning up, configurable as `early_warning_response_days` — it is not a deadline from the contract.

**The agent records; it does not advise.** It will not tell you whether a warning is required, what it
entitles anyone to, or whether something is a compensation event. Ask it and it says that is for the
Project Manager or the commercial team, and offers to record the warning or pass the question on. That
boundary is enforced by a rule in the prompt and by the `contract-advice-request` eval.

The register starts empty on a fresh clone. Raising one on a call is the quickest way to see it work.

## Power BI

The app serves five flat tables:

- `http://localhost:8000/api/export/risks.csv`: one row per risk, including scores, rating, quality score
  and grade, the JSON list of what's missing, `expected_cost_gbp` (exposure × likelihood midpoint) and
  `source` (seed or voice)
- `http://localhost:8000/api/export/mitigations.csv`: actions, with `is_overdue` and `days_overdue`
- `http://localhost:8000/api/export/early_warnings.csv`: early warnings given, with the matter, the
  contract effects as a `;`-separated list, who it went to, and `is_overdue` / `days_overdue` against the
  project's response target
- `http://localhost:8000/api/export/history.csv`: the audit trail of every change
- `http://localhost:8000/api/export/early_warning_history.csv`: the same for early warnings

To connect, choose **Get Data → Web** in Power BI Desktop and paste each URL. Relate `risk_id` from
`risks` to `mitigations`, `history` and `early_warnings`, and `ew_id` to `early_warning_history`.

Visuals worth building:
- a quality score distribution by package;
- how quality scores change as risks are updated (from `history`);
- a likelihood × impact heatmap;
- overdue action ageing;
- voice-captured versus manually entered quality;
- early warnings given per month, and how many are past the response target.

## Project layout

```
app/
  main.py        FastAPI: test page, /api/session, /api/voice, /api/chat, /api/risks, /api/kpis, CSV exports
  agent.py       Runs the 5 steps for each thing the caller says
  prompts.py     How the agent interviews: cause-event-effect, one question at a time, safety guard
  tools.py       Tool definitions the LLM sees + safe dispatcher
  risk.py        Register logic: search, quality check, create, update, mitigations, KPIs, exports
  quality.py     The rubric
  similarity.py  Duplicate search (keywords + construction synonyms; easy to swap for embeddings)
  project.py     Packages, categories, people, scales, ratings
  llm.py         Tool-calling loop for Claude and OpenAI
  speech.py      STT (OpenAI or local Whisper) and TTS (OpenAI, LiveKit cloned voice, or browser)
  db.py          SQLite schema: risks, mitigations, risk_history
data/project.json             Project reference data (fictional)
data/seed_*.csv               Synthetic Risk Register and Mitigation Register
scripts/generate_synthetic_register.py   Rebuild the synthetic data
static/index.html             Test console
chat_cli.py                   Text-only chat in the terminal
tests/                        pytest suite (no keys or network needed)
evals/                        scripted conversations for prompt tuning (needs a live model)
```

## Tests and data

```bash
pytest -q                                            # rubric, register, full pipeline, SDK request shapes
python chat_cli.py                                   # type instead of talk
python scripts/generate_synthetic_register.py        # new synthetic data (then delete data/risk_register.db)
```

## For your CV

> Built a voice AI agent that captures construction project risks in conversation and saves them as
> structured, quality-scored entries in a Risk and Mitigation Register (Python, FastAPI, speech-to-text,
> LLM tool calling, SQLite, Power BI). It includes a deterministic 100-point risk quality rubric,
> duplicate detection and a full audit trail. Data is synthetic and modelled on UK rail infrastructure
> programmes.

## Next steps

1. **Better duplicate search:** compare the keyword matcher with embeddings on a labelled set of duplicate
   pairs, and write up the results.
2. **Microsoft Fabric:** land the register in a Lakehouse (notebook or Dataflow Gen2) and build a Direct
   Lake report.
3. **Phone line:** connect a Twilio number so site teams can call in. Reuse `VoiceAgent`.
4. **Evals:** script 30+ conversations, run them through `/api/chat`, and track the average quality score
   of the risks the agent creates.
