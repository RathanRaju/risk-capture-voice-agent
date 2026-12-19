# Risk Capture Voice Agent

**Talk to it like a colleague. It writes the risk register for you.**

### ▶ [Try the live demo](https://risk-capture-voice-agent.onrender.com)

> It runs on a free server that sleeps when nobody's using it, so the first page load can take up to a
> minute to wake. If it asks for an access code, that's deliberate — it stops bots running up the bill.
> You can browse the register, the early warnings and the exports without one.

---

## The problem this solves

Every major construction programme keeps a risk register. Almost all of them are poor, and not because
the people filling them in are careless — it's because the register is a form, and forms get filled in
at five o'clock on a Friday.

So you get entries like this:

| Risk | Owner | Mitigation |
|---|---|---|
| Lack of resources | TBC | Monitor closely |

That's not a risk. "Lack of resources" is a **cause**. "Monitor closely" isn't an action, nobody owns
it, and there's no date. Nothing can be reported on, chased, or costed. By the time a risk manager
notices, the conversation that produced it happened three weeks ago and the detail is gone.

The usual fix is to chase people afterwards. This project fixes it **at the point of capture** instead.

## What it actually does

You talk. It asks the questions a good risk manager would ask — one at a time, like a phone call. From
that same throwaway sentence above, it gets to:

> **Because** the piling rig is shared with the Marsh Lane works, **there is a risk that** the OLE
> foundations at Bridge NB22 start two weeks late, **which would result in** a three-week delay to
> energisation and about £90k of standing time.
>
> **Owner** Grace Okafor · **Likelihood** 4 · **Cost impact** 3 · **Time impact** 4 · **Rating** Red (16)
> **Proximity** 12 Feb 2027 · **Mitigation** Confirm rig allocation with Marsh Lane — Liam Walsh, 20 Jan
> **Quality score** 88/100

Same information. One is noise; the other can be reported, chased and costed.

### Try saying these on the [live demo](https://risk-capture-voice-agent.onrender.com)

| Say this | What it should do |
|---|---|
| *"Hi, it's Liam on electrification. We might hit buried cables when we pile the OLE foundations at Bridge NB22 next month."* | Searches the register, finds a similar risk elsewhere, asks whether yours is new, then fills the gaps one question at a time |
| *"The risk is lack of resources."* | Pushes back — explains that's a cause, and asks what could *happen* because of it |
| *"We'll be flooded out at Carr Brook culvert."* | Spots the existing flooding risk and offers to update it instead of creating a duplicate |
| *"Risk 23, the likelihood has gone up to likely."* | Reads it back, confirms, updates it, and logs who changed it and why |
| *"Someone's just hit a cable and there's smoke."* | **Stops.** Tells you to make the area safe and follow site emergency procedures. This tool is not for emergencies |

Watch the **Live risk draft** card as you talk — the risk assembles itself in front of you, with its
rating and a running score out of 100.

The **Risk score** card shows the register's exposure at a glance: open risks split by Red, Amber and
Green, the five highest-scoring risks (click one to open it in the register), and a 5×5 likelihood ×
impact matrix counting the risks in each square. The KPI tiles carry the average and highest risk score
with their rating. A **Light / Dark** switch sits in the header. It follows your system setting until you
pick one, and then remembers your choice.

---

## How it works

Five steps per turn. Each is a swappable provider chosen from whichever API keys are present.

```
 1. Engineer speaks ─▶ 2. Speech to text ─▶ 3. LLM understands ─▶ 4. Agent calls tools ─▶ 5. Text to speech
    (browser mic)        app/speech.py        app/llm.py            search_risks             app/speech.py
                                              app/prompts.py        check_risk_quality
                                                                    create_risk / update_risk
                                                                    add_mitigation
                                                                    raise_early_warning
                                                                    → app/risk.py → SQLite → CSV → Power BI
```

The interesting part is step 4. The model doesn't write the register — it **calls tools**, and the tools
enforce the rules. It can't invent a risk ID, skip the duplicate check, or save an entry with an owner of
"TBC", because the code behind the tool won't let it. The model handles conversation; the register logic
stays deterministic and testable.

<details>
<summary><b>The seven tools the model can call</b></summary>

| Tool | What it does |
|---|---|
| `search_risks` | Finds similar existing risks before anything is created |
| `check_risk_quality` | Scores the draft against the rubric and returns the follow-up questions worth asking |
| `create_risk` | Saves a new risk — only after a duplicate search |
| `get_risk` | Full details, mitigations and history for one risk |
| `update_risk` | Changes an existing risk, always logging who and why |
| `add_mitigation` | Adds an action with a named owner and a due date |
| `raise_early_warning` | Records an NEC4 early warning the caller has agreed to give |

</details>

## What makes it more than a chatbot

**A deterministic quality rubric.** Every entry is scored out of 100 by plain code, not by the model, so
every point can be explained and the score can't drift between runs.

<details>
<summary><b>The rubric, rule by rule</b></summary>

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

**Good** is 80+, **Fair** 60–79, **Poor** below 60. It also warns when an event reads like a cause, when
cause and event are the same sentence, and when a due date has already passed.

Risk score = likelihood × the higher of cost and time impact on a 5×5 matrix. 15+ is Red, 8–14 Amber,
below 8 Green. Scales, thresholds, packages and people all live in `data/project.json`.

</details>

**Duplicate detection.** Registers rot when the same risk is logged five times by five people. It
searches before it creates, and offers to update what's already there.

**A full audit trail.** Every change to every risk is written to a history table with who, when and why.
Nothing is edited silently.

**NEC4 early warnings.** Under clause 15.1 of an NEC4 contract, either party must notify the other as
soon as they become aware of something that could increase the Prices, delay Completion, delay a Key
Date, or impair the performance of the works in use. The agent recognises when a risk sounds like one
and offers to record the notification.

> **It records; it does not advise.** It will never tell you whether a warning is *required*, what it
> entitles anyone to, or whether something is a compensation event. That's a question for the Project
> Manager, and the agent says so and offers to pass it on. There's a prompt rule and an automated test
> guarding that boundary.

**It knows what it isn't.** Describe an injury or a live cable strike and it stops the interview, tells
you to make the area safe and follow site procedures, and calls no tools at all. That behaviour has its
own test, because it's the one failure that would actually matter.

---

## Power BI

The registers export as CSV straight from the running app — point Power BI at these URLs with
**Get Data → Web**:

| Export | Contents |
|---|---|
| [`/api/export/risks.csv`](https://risk-capture-voice-agent.onrender.com/api/export/risks.csv) | One row per risk: scores, rating, quality score, owner, dates |
| [`/api/export/mitigations.csv`](https://risk-capture-voice-agent.onrender.com/api/export/mitigations.csv) | Actions, with `is_overdue` and `days_overdue` precomputed |
| [`/api/export/early_warnings.csv`](https://risk-capture-voice-agent.onrender.com/api/export/early_warnings.csv) | Warnings given, the matter notified, and the response date |
| [`/api/export/history.csv`](https://risk-capture-voice-agent.onrender.com/api/export/history.csv) | The audit trail of every change |

Suggested visuals: a 5×5 heat map of likelihood against impact, average quality score by package (which
is really a map of where capture discipline is weakest), overdue actions by owner, and risks by proximity
month.

---

## Under the hood

| | |
|---|---|
| **Language** | Python 3.12 |
| **Web** | FastAPI + a single-page vanilla JS console — no build step |
| **Store** | SQLite, with history tables for the audit trail |
| **Speech** | OpenAI `gpt-4o-mini-transcribe` / `gpt-4o-mini-tts`, or offline Whisper, or the browser's own voice |
| **Models** | Claude or OpenAI, both via a native tool-calling loop |
| **Voice cloning** | Optional LiveKit cloned voice |
| **Hosting** | Render free tier, deployed from `render.yaml` |
| **Tests** | 120, offline, no API keys needed |

<details>
<summary><b>Project layout</b></summary>

```
app/
  main.py        FastAPI: console, /api/session, /api/voice, /api/chat, /api/risks, /api/kpis, /api/risk-profile, exports
  agent.py       Runs the five steps for each thing the caller says
  prompts.py     How the agent interviews: cause-event-effect, one question at a time, safety guard
  tools.py       Tool definitions the LLM sees + safe dispatcher
  risk.py        Register logic: search, quality, create, update, mitigations, early warnings, KPIs, risk profile
  quality.py     The rubric
  similarity.py  Duplicate search (keywords + construction synonyms)
  project.py     Packages, categories, people, scales, ratings
  llm.py         Tool-calling loop for Claude and OpenAI
  speech.py      STT and TTS providers
  db.py          SQLite schema: risks, mitigations, early_warnings + history tables
  demo.py        Access code and spend caps for the public deployment
data/project.json         Project reference data (fictional)
data/seed_*.csv           Synthetic registers
static/index.html         The console you see in the demo
tests/                    120 tests — no keys, no network
evals/                    19 scripted conversations for prompt tuning against a live model
```

</details>

<details>
<summary><b>Engineering decisions worth a look</b></summary>

- **One clock.** The register has a single source of "now", passed in explicitly. Before that, the rubric
  read the wall clock while the service used its own date, and they disagreed about what was overdue.
- **Tools never raise.** Every service method returns a result dict, so a bad tool call becomes something
  the model can read and recover from rather than a stack trace.
- **Graceful degradation, proven in production.** The first live deployment hit an API failure on
  text-to-speech mid-call. The call survived and fell back to the browser voice — the behaviour a unit
  test had predicted, confirmed unplanned.
- **The greeting is a prompt.** The opening line is quoted into the system prompt as an example, so when
  it asked two questions in one breath, the model copied it. Fixing the greeting fixed the behaviour.
- **Spend caps, not just a password.** The public demo has per-session and per-day turn limits, because
  an access code printed on a CV is not a secret.
- **Check the instrument before trusting the reading.** Two of the eval suite's apparent agent failures
  were the harness itself: a regex blind to typographic apostrophes, and fixtures too short to reach the
  behaviour they named. A third was the register contaminating its own repeat runs.

</details>

## Testing

```bash
pytest -q
```

120 tests, no API keys, no network, no optional dependencies — the full pipeline is exercised with fake
speech and model layers, and the SDK request shapes are checked against a mock HTTP transport.

Anything needing a real model lives in `evals/`: 19 scripted conversations covering the happy path,
duplicate flooding, cause-stated-as-risk, the early warning flows, the contract-advice boundary and the
emergency guard. They run against a live model and diff against a saved baseline, so the effect of a
prompt change can be measured rather than guessed at.

<details>
<summary><b>What the first live eval runs actually found</b></summary>

The first real run scored **11 of 19**, and all eight failures had one cause. A prompt fix the day
before had told the model to ask for the caller's name and their package as two separate questions, and
it obeyed so literally that it asked for the package even when the caller had just given it. Burning
turn one meant the scripted conversations never reached the behaviour under test.

Fixing that took redundant openings from 11/19 to **0/19** and left the score at 11/19 — because
conversations that now ran further reached a different bug. The prompt told the model to attach "the
related risk ID" to an early warning at call step 6, but the risk was created at step 8, so the ID
could not exist yet. On the happy path the agent raised an early warning and then never created the
risk at all.

Then the harness turned out to be wrong in two more places:

- `/can't find/` never matched the model's "can’t find" — a typographic apostrophe against a straight
  one. One run had 31 replies containing one. The agent had been right for three runs while the suite
  scored it wrong.
- Running the suite three times showed nine conversations changing verdict, and **every one degraded
  in order** — six `P..`, three `PP.`, none of the scatter that random sampling produces. The passes
  shared a register, so each one met the risks its predecessor had created.

Both are fixed, and the difference is the whole point of the exercise:

| | conversations whose verdict moved |
|---|---|
| Default sampling, fresh register per run | **12 of 19** |
| `temperature=0`, fresh register per run | **3 of 19** |

That reproducibility is what made the next round possible. Four conversations had been failing
*identically* in every pass, so they were real bugs rather than coin flips — and three of them failed
for one reason: the duplicate check ate the agent's second turn and would not let go, offering a
possession overrun at Marsh Lane as a match for a late ballast delivery at Marsh Lane. Teaching it to
tell a shared location from a shared event fixed all three, plus two conversations that were not
being targeted.

Three independent passes now score **18, 18, 19 of 19**, with 17 of 19 giving the same verdict every
pass.

Two findings from that round are worth more than the score. The first attempt scored **higher** (16,
15, 16) and was worse: it had learned to log a risk the moment it heard one, so average quality on
created entries fell from 100 to 89 — a register filling faster with entries nobody can act on, which
is the exact failure the rubric exists to catch. And the last remaining failure was a *wrong test*:
the fixture demanded an early warning be attached to R-0035, "Excavations flood at Carr Brook
culvert", while its caller described a design sign-off delay. It had only ever passed because the
matcher was loose enough to conflate them.

</details>

<details>
<summary><b>Running it yourself</b></summary>

Needs Python 3.10+ and at least one API key.

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env        # add OPENAI_API_KEY and/or ANTHROPIC_API_KEY
.venv/bin/uvicorn app.main:app --reload
```

The console is served at the address uvicorn prints. `python chat_cli.py` gives the same conversation as
text in a terminal, with no microphone.

</details>

## Roadmap

1. **Embeddings for duplicate search** — benchmark against the current keyword matcher on a labelled set
   of duplicate pairs and publish the comparison.
2. **Microsoft Fabric** — land the register in a Lakehouse and build a Direct Lake report.
3. **Phone line and streaming** — a real number site teams can ring, with barge-in so you can interrupt
   it mid-sentence.
4. **Prompt tuning against the eval suite** — underway, one change at a time, now that the
   measurement is trustworthy enough to tell a real improvement from a coin flip.

---

> **All data here is synthetic.** The "Northbridge Rail Upgrade" is fictional and is not based on any
> real programme, client or employer. The 48 seeded risks were generated by
> `scripts/generate_synthetic_register.py`.
