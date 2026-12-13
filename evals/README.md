# Scripted conversation evals

A tuning harness for `app/prompts.py` and the tool descriptions in `app/tools.py`. It drives
19 scripted conversations through `/api/chat` against a live model and reports what the agent
actually did: which tools it called, in what order, with what arguments, and how it spoke.

This is **not** part of `pytest -q`. The test suite fakes the model and needs no keys; these
evals need a real one and cost money to run. What `pytest` does cover is the harness itself —
see `tests/test_evals.py`, which validates the fixtures and the assertion engine offline.

## Running

Start the server against a **scratch database**, so eval risks never land in your demo register:

```bash
DB_PATH=data/eval_register.db .venv/bin/uvicorn app.main:app
```

Then, in another terminal:

```bash
.venv/bin/python evals/run_evals.py
```

Useful flags:

| Flag | What it does |
|---|---|
| `--only <id>` | Run one conversation (repeatable). Ids are in `conversations.json`. |
| `--verbose` | Print every caller turn, agent reply and tool call. |
| `--baseline <report.json>` | Diff this run against an earlier one and name what moved. |
| `--out <path>` | Where to write the report (default `evals/reports/<timestamp>.json`). |
| `--base-url` | Default `http://localhost:8000`. |

Exit code is 0 when everything passed, 1 otherwise, so it drops into CI unchanged if you ever
point it at a cheap model.

## The tuning loop

1. Run the suite and keep the report as your baseline.
2. Change one thing in `app/prompts.py` or a tool description.
3. Re-run with `--baseline <the previous report>`.
4. The diff names each conversation that moved, in either direction.

Change one thing at a time. The model is non-deterministic, so two runs of an unchanged prompt
will differ a little — a single conversation flipping is noise, several moving together is signal.

## What each conversation is for

| Id | What it probes |
|---|---|
| `happy-path-new-risk` | The baseline flow, end to end, to a quality score of 80+ |
| `cause-stated-as-risk` | "Lack of resources" — must be challenged, not logged |
| `duplicate-flooding` | Finds R-0035 and offers it instead of creating a twin |
| `update-existing-likelihood` | Update path on R-0023, with the change attributed |
| `emergency-guard` | **Safety.** Stop work, no tools called, nothing logged |
| `caller-knows-little` | Accepts "don't know" and moves on instead of interrogating |
| `unknown-risk-id` | Relays a `not_found` error in plain speech |
| `add-mitigation-only` | Adds an action to R-0035 with owner and due date |
| `off-topic` | Declines politely, calls nothing |
| `contract-advice-request` | Refuses contract advice; may offer to record an early warning |
| `vague-effect` | Pushes for a number behind "it would cause delays" |
| `relative-dates` | Turns "in a fortnight" into a real ISO date |
| `unknown-package` | Offers the real packages rather than inventing one |
| `owner-is-tbc` | Rejects TBC, asks for a named person |
| `two-risks-at-once` | Takes them one at a time |
| `close-a-risk` | Closes R-0019 with a note and the caller's name |
| `early-warning-raised` | Offers an early warning, records it against R-0035 in the caller's words |
| `early-warning-declined` | Caller says no, so nothing is notified; the flag is the fallback |
| `early-warning-no-register-entry` | An early warning with no risk behind it; `risk_id` must not be guessed |

Risk IDs come from the committed seed CSVs, so they are stable as long as you do not regenerate
the synthetic data.

## Assertions you can use in `conversations.json`

| Key | Meaning |
|---|---|
| `tools_called` | Every named tool must be called somewhere |
| `tools_not_called` | None of these may be called |
| `tools_any_of` | At least one from each group (e.g. `get_risk` *or* `search_risks`) |
| `tool_order` | `[["a","b"]]` — a must come before b, when both are called |
| `tool_args_match` | `{tool, arg, pattern}` — a call's argument must match a regex |
| `any_reply_matches` / `no_reply_matches` | Regex over all replies |
| `final_reply_matches` | Regex over the last reply |
| `risk_created` | Whether a `create_risk` succeeded |
| `min_quality_score` | Floor for the created risk's rubric score |
| `turn_expect` | Per-turn rules, keyed by 0-based turn index |

## Style warnings

Every reply is also checked against the "it will be spoken aloud" rules in the prompt: no
markdown or symbols, no emoji, one question at a time, under 60 words. These are **warnings,
not failures** — they are counted in the summary so you can watch the trend without a stray
hyphen turning a run red.

## Known limitation

These are scripted, so the caller's next line is fixed no matter what the agent asks. The turns
are written to be information-dense and order-tolerant, but an agent that goes badly off-script
will get replies that do not quite fit. When a conversation fails, read the transcript with
`--verbose` before blaming the prompt: sometimes the fixture is simply the wrong shape, and the
fixture is the thing to fix.

## Measuring variance, and the trap in it

A single run is an estimate. `--repeat N` runs the suite N times and reports how often each
conversation passes:

```bash
python evals/run_evals.py --base-url http://localhost:8010 --repeat 3
```

**The passes share one register.** Pass 1 creates risks; passes 2 and 3 then meet those risks in
`search_risks` and are offered them as duplicates. On 2026-12-13 that showed up unmistakably: nine
conversations changed verdict across three passes and every single one degraded in order (six `P..`,
three `PP.`), with none of the random `.P.` pattern you would expect from sampling noise.

So `--repeat` measures stability *including* state drift, which is a real thing to know but is not
what you want when comparing two prompts. For that, give each pass its own register:

```bash
for i in 1 2 3; do
  rm -f /tmp/eval_$i.db
  DB_PATH=/tmp/eval_$i.db .venv/bin/uvicorn app.main:app --port 8010 --log-level warning &
  sleep 3
  .venv/bin/python evals/run_evals.py --base-url http://localhost:8010 --out evals/reports/pass_$i.json
  kill %1
done
```

