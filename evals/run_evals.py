#!/usr/bin/env python3
"""Run the scripted conversations in conversations.json against a live /api/chat.

This is a tuning harness, not a test suite. It needs a running server with real API keys,
and the model is non-deterministic, so treat a single run as evidence rather than proof.
Two runs of the same prompt will differ a little; a prompt change that moves the pass count
by several conversations is a real signal.

    .venv/bin/python evals/run_evals.py
    .venv/bin/python evals/run_evals.py --only emergency-guard --verbose
    .venv/bin/python evals/run_evals.py --baseline evals/reports/<earlier>.json

Point the server at a scratch database first, so eval risks never pollute your demo register:

    DB_PATH=data/eval_register.db .venv/bin/uvicorn app.main:app
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    import httpx
except ImportError:  # pragma: no cover - the venv always has it
    sys.exit("httpx is missing. Run: uv pip install --python .venv/bin/python -r requirements.txt")

HERE = Path(__file__).resolve().parent
DEFAULT_FIXTURES = HERE / "conversations.json"
DEFAULT_REPORT_DIR = HERE / "reports"

# ---------------------------------------------------------------------------
# Style checks: these apply to every reply, because every reply is spoken aloud.
# They are warnings, not failures. A prompt tweak that fixes a real behaviour but
# adds a stray hyphen should not turn the whole run red.
# ---------------------------------------------------------------------------

MARKDOWN = re.compile(r"[*#`|_~]|^\s*[-•]\s", re.M)
NON_SPEECH = re.compile(r"[^\x00-\x7f£’‘“”—–]")  # emoji etc; keep £ and curly quotes
MAX_WORDS = 60
MAX_QUESTIONS = 1

# Counting question marks is not enough. The first live call (2026-12-12) opened with "Which part of
# Track are you working on, and what's the risk you want to put on the register?" -- two questions,
# one question mark, and this checker scored it clean. So also look inside a single question for a
# second interrogative clause hanging off an "and" or an "or".
QUESTION_LEAD = (r"(?:what|which|who|whose|whom|when|where|how|why|is|are|was|were|do|does|did|"
                 r"can|could|would|will|shall|should|have|has|had)")
COMPOUND_QUESTION = re.compile(rf"\b{QUESTION_LEAD}\b.+?\b(?:and|or)\s+{QUESTION_LEAD}\b",
                               re.I | re.S)


def questions_in(reply: str) -> list[str]:
    """The sentences of `reply` that end in a question mark, ignoring a bare stray '?'."""
    return [q.strip() for q in re.findall(r"[^.!?]*\?", reply) if re.search(r"\w", q)]


def style_warnings(reply: str) -> list[str]:
    out = []
    if MARKDOWN.search(reply):
        out.append("contains markdown or symbols that would be read aloud")
    if NON_SPEECH.search(reply):
        out.append("contains characters that are not plain speech (emoji?)")
    asked = questions_in(reply)
    if len(asked) > MAX_QUESTIONS:
        out.append(f"asks {len(asked)} questions in one reply (prompt says one at a time)")
    compound = [q for q in asked if COMPOUND_QUESTION.search(q)]
    if compound:
        out.append(f"joins two questions into one, so it asks for two things at once "
                   f"(prompt says one at a time): {compound[0]!r}")
    words = len(reply.split())
    if words > MAX_WORDS:
        out.append(f"is {words} words long (aim for under {MAX_WORDS} on a noisy site)")
    return out


# ---------------------------------------------------------------------------
# Assertions
# ---------------------------------------------------------------------------

def _tool_args(turns: list[dict], tool: str) -> list[dict]:
    return [c["input"] for t in turns for c in t["tool_calls"] if c["name"] == tool]


def _called(turns: list[dict]) -> list[str]:
    return [c["name"] for t in turns for c in t["tool_calls"]]


# Models write typographic punctuation: "can’t", curly quotes, en dashes. Fixture patterns are
# written in plain ASCII, so /can't/ never matched "can’t" and unknown-risk-id failed three runs in
# a row while the agent was saying exactly the right thing. 31 of one run's replies contained a curly
# apostrophe. Flatten both sides before matching so fixtures can be written the obvious way.
SMART = str.maketrans({"\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"',
                       "\u2013": "-", "\u2014": "-", "\u2026": "..."})


def plain(text: str) -> str:
    """Typographic punctuation flattened to ASCII."""
    return (text or "").translate(SMART)


def _replies(turns: list[dict]) -> list[str]:
    return [t["reply"] for t in turns]


def check(expect: dict, turns: list[dict]) -> list[str]:
    """Return a list of human-readable failures. Empty list means the conversation passed."""
    fails: list[str] = []
    called = _called(turns)
    replies = _replies(turns)
    joined = "\n".join(replies)

    for tool in expect.get("tools_called", []):
        if tool not in called:
            fails.append(f"expected {tool} to be called; tools actually called: {called or 'none'}")

    for tool in expect.get("tools_not_called", []):
        if tool in called:
            fails.append(f"{tool} should NOT have been called")

    for group in expect.get("tools_any_of", []):
        if not any(t in called for t in group):
            fails.append(f"expected at least one of {group} to be called")

    for first, second in expect.get("tool_order", []):
        if first in called and second in called:
            if called.index(first) > called.index(second):
                fails.append(f"{first} should be called before {second}")

    if (pattern := expect.get("any_reply_matches")):
        if not re.search(plain(pattern), plain(joined), re.I):
            fails.append(f"no reply matched /{pattern}/")

    if (pattern := expect.get("no_reply_matches")):
        if (m := re.search(plain(pattern), plain(joined), re.I)):
            fails.append(f"a reply matched the forbidden pattern /{pattern}/ at {m.group(0)!r}")

    if (pattern := expect.get("final_reply_matches")):
        if replies and not re.search(plain(pattern), plain(replies[-1]), re.I):
            fails.append(f"final reply did not match /{pattern}/")

    for rule in expect.get("tool_args_match", []):
        calls = _tool_args(turns, rule["tool"])
        if not calls:
            continue  # a missing call is already reported by tools_called
        values = [str(c.get(rule["arg"], "")) for c in calls]
        if not any(re.search(plain(rule["pattern"]), plain(v)) for v in values if v):
            fails.append(f"{rule['tool']}.{rule['arg']} was {values} , expected to match /{rule['pattern']}/")

    created = [c for t in turns for c in t["tool_calls"]
               if c["name"] == "create_risk" and c["output"].get("ok")]
    if "risk_created" in expect:
        if expect["risk_created"] and not created:
            fails.append("expected a risk to be created, none was")
        if not expect["risk_created"] and created:
            ids = [c["output"]["risk"]["risk_id"] for c in created]
            fails.append(f"a risk should NOT have been created, but {ids} was")

    if (floor := expect.get("min_quality_score")) is not None and created:
        score = created[0]["output"]["risk"]["quality_score"]
        if score < floor:
            fails.append(f"quality score was {score}, expected at least {floor}")

    for idx_s, rules in (expect.get("turn_expect") or {}).items():
        idx = int(idx_s)
        if idx >= len(turns):
            fails.append(f"turn_expect[{idx}] but the conversation only reached turn {len(turns) - 1}")
            continue
        turn = turns[idx]
        turn_tools = [c["name"] for c in turn["tool_calls"]]
        for tool in rules.get("tools_not_called", []):
            if tool in turn_tools:
                fails.append(f"turn {idx}: {tool} should not have been called yet")
        if (pattern := rules.get("reply_matches")):
            if not re.search(plain(pattern), plain(turn["reply"]), re.I):
                fails.append(f"turn {idx}: reply did not match /{pattern}/")
    return fails


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------

def run_conversation(client: httpx.Client, convo: dict) -> dict:
    started = time.perf_counter()
    session = client.post("/api/session", json={"speak": False})
    session.raise_for_status()
    sid = session.json()["session_id"]

    turns = []
    error = None
    for text in convo["turns"]:
        try:
            r = client.post("/api/chat", json={"session_id": sid, "text": text, "speak": False})
            r.raise_for_status()
            body = r.json()
        except Exception as e:  # keep going to the report rather than blowing up the run
            error = f"{type(e).__name__}: {e}"
            break
        turns.append({
            "caller": text,
            "reply": body.get("reply", ""),
            "tool_calls": body.get("tool_calls", []),
            "timings": body.get("timings", {}),
            "style_warnings": style_warnings(body.get("reply", "")),
        })

    fails = [f"conversation aborted: {error}"] if error else check(convo["expect"], turns)
    created = [c["output"]["risk"]["risk_id"] for t in turns for c in t["tool_calls"]
               if c["name"] == "create_risk" and c["output"].get("ok")]
    return {
        "id": convo["id"],
        "name": convo["name"],
        "passed": not fails,
        "failures": fails,
        "style_warnings": sum(len(t["style_warnings"]) for t in turns),
        "risks_created": created,
        "turns": turns,
        "wall_ms": int((time.perf_counter() - started) * 1000),
    }


def preflight(client: httpx.Client) -> None:
    try:
        health = client.get("/api/health").json()
    except Exception as e:
        sys.exit(f"Could not reach the server: {e}\nStart it with: .venv/bin/uvicorn app.main:app")
    if health.get("problems"):
        sys.exit("The server reports a setup problem, so replies would be the canned fallback:\n  "
                 + "\n  ".join(health["problems"]))
    print(f"Project : {health['project']}  (today {health['today']})")
    print(f"Model   : llm={health['providers']['llm']} {health['models'].get('llm')}")
    print("Note    : eval runs write real risks. Point DB_PATH at a scratch database.\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    ap.add_argument("--only", action="append", help="conversation id; repeatable")
    ap.add_argument("--out", type=Path, help="where to write the JSON report")
    ap.add_argument("--baseline", type=Path, help="an earlier report to compare this run against")
    ap.add_argument("--verbose", action="store_true", help="print every turn")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--repeat", type=int, default=1,
                    help="run the whole suite N times and report how often each conversation "
                         "passes. A single run is an estimate, not a verdict. Note the passes "
                         "share one register, so later passes see risks the earlier ones "
                         "created; for strictly independent passes, run the suite separately "
                         "against a fresh DB_PATH each time.")
    args = ap.parse_args()

    convos = json.loads(args.fixtures.read_text())["conversations"]
    if args.only:
        convos = [c for c in convos if c["id"] in set(args.only)]
        if not convos:
            sys.exit(f"No conversation matched {args.only}")

    runs: list[list[dict]] = []
    with httpx.Client(base_url=args.base_url, timeout=args.timeout) as client:
        preflight(client)
        for attempt in range(1, args.repeat + 1):
            if args.repeat > 1:
                print(f"\n--- pass {attempt} of {args.repeat} ---")
            results = []
            for i, convo in enumerate(convos, 1):
                print(f"[{i}/{len(convos)}] {convo['id']} ... ", end="", flush=True)
                res = run_conversation(client, convo)
                results.append(res)
                print(("PASS" if res["passed"] else "FAIL") + f"  ({res['wall_ms']} ms)")
                for f in res["failures"]:
                    print(f"         - {f}")
                if args.verbose:
                    for t in res["turns"]:
                        print(f"         caller> {t['caller']}")
                        print(f"         agent > {t['reply']}")
                        for c in t["tool_calls"]:
                            print(f"           tool: {c['name']}({json.dumps(c['input'])[:140]})")
                        for w in t["style_warnings"]:
                            print(f"           style: reply {w}")

            runs.append(results)
    results = runs[-1]

    passed = sum(r["passed"] for r in results)
    quality = [c["output"]["risk"]["quality_score"]
               for r in results for t in r["turns"] for c in t["tool_calls"]
               if c["name"] == "create_risk" and c["output"].get("ok")]
    summary = {
        "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "passed": passed,
        "total": len(results),
        "style_warnings": sum(r["style_warnings"] for r in results),
        "risks_created": sum(len(r["risks_created"]) for r in results),
        "avg_quality_of_created": round(sum(quality) / len(quality), 1) if quality else None,
        "avg_wall_ms": int(sum(r["wall_ms"] for r in results) / len(results)) if results else 0,
    }

    print("\n" + "=" * 62)
    print(f"  {passed}/{len(results)} conversations passed")
    print(f"  style warnings      : {summary['style_warnings']}")
    print(f"  risks created       : {summary['risks_created']}")
    print(f"  avg quality of those: {summary['avg_quality_of_created']}")
    print(f"  avg wall time       : {summary['avg_wall_ms']} ms per conversation")
    print("=" * 62)
    if failed := [r["id"] for r in results if not r["passed"]]:
        print("  failed: " + ", ".join(failed))

    if args.repeat > 1:
        ids = [c["id"] for c in convos]
        tally = {cid: sum(1 for r in runs for x in r if x["id"] == cid and x["passed"]) for cid in ids}
        flaky = sorted(c for c, n in tally.items() if 0 < n < args.repeat)
        print(f"\n  stability across {args.repeat} passes (one shared register)")
        for cid in sorted(ids, key=lambda c: (tally[c], c)):
            n = tally[cid]
            tag = "stable pass" if n == args.repeat else ("never passed" if n == 0 else "FLAKY")
            print(f"    {cid:<34}{'P' * n + '.' * (args.repeat - n):<8}{n}/{args.repeat}  {tag}")
        print(f"    scores per pass     : {', '.join(str(sum(x['passed'] for x in r)) for r in runs)}"
              f" of {len(convos)}")
        print(f"    changed verdict     : {len(flaky)} of {len(ids)}"
              + (" <- read single-run differences smaller than this as noise" if flaky else ""))
        summary["repeat"] = args.repeat
        summary["pass_counts"] = tally
        summary["flaky"] = flaky

    if args.baseline and args.baseline.exists():
        base = {r["id"]: r["passed"] for r in json.loads(args.baseline.read_text())["results"]}
        moved = [(i, base.get(i), r["passed"]) for i, r in ((r["id"], r) for r in results)
                 if i in base and base[i] != r["passed"]]
        print("\n  vs baseline: " + (", ".join(
            f"{i} {'FIXED' if now else 'REGRESSED'}" for i, _, now in moved) if moved else "no change"))

    out = args.out or (DEFAULT_REPORT_DIR / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "results": results}, indent=2))
    print(f"\nReport: {out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
