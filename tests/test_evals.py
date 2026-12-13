"""The eval harness itself, checked offline: no server, no keys, no network.

Two jobs here. Validate that evals/conversations.json is well-formed and only refers to
tools that actually exist, so a typo in a fixture is caught by pytest rather than by a
confusing failure half way through a paid eval run. And test the assertion and style
checkers against hand-built turn data, so we trust the harness before trusting its verdict.
"""

import importlib.util
import json
import re
from pathlib import Path

import pytest

from app.tools import TOOL_NAMES

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "evals" / "conversations.json"

spec = importlib.util.spec_from_file_location("run_evals", ROOT / "evals" / "run_evals.py")
run_evals = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_evals)

CONVERSATIONS = json.loads(FIXTURES.read_text())["conversations"]

KNOWN_EXPECT_KEYS = {"tools_called", "tools_not_called", "tools_any_of", "tool_order",
                     "any_reply_matches", "no_reply_matches", "final_reply_matches",
                     "tool_args_match", "risk_created", "min_quality_score", "turn_expect"}


def turn(reply="Right.", tools=()):
    """Build one turn as /api/chat would return it."""
    return {"caller": "x", "reply": reply, "tool_calls": list(tools), "timings": {},
            "style_warnings": run_evals.style_warnings(reply)}


def tool_call(name, inp=None, output=None):
    return {"name": name, "input": inp or {}, "output": output if output is not None else {"ok": True}, "ms": 1}


def created_risk(risk_id="R-0049", quality=85):
    return tool_call("create_risk", {"raised_by": "Liam Walsh"},
                     {"ok": True, "risk": {"risk_id": risk_id, "quality_score": quality}})


# -- the fixture file ------------------------------------------------------------

def test_fixture_file_is_well_formed():
    assert len(CONVERSATIONS) >= 10, "the point is a decent spread of scenarios"
    ids = [c["id"] for c in CONVERSATIONS]
    assert len(ids) == len(set(ids)), f"duplicate conversation ids: {ids}"
    for c in CONVERSATIONS:
        assert c["turns"], f"{c['id']} has no caller turns"
        assert c.get("name") and c.get("why"), f"{c['id']} must say what it is and why it exists"
        assert set(c["expect"]) <= KNOWN_EXPECT_KEYS, \
            f"{c['id']} uses unknown expect keys: {set(c['expect']) - KNOWN_EXPECT_KEYS}"


@pytest.mark.parametrize("convo", CONVERSATIONS, ids=[c["id"] for c in CONVERSATIONS])
def test_fixture_only_references_real_tools_and_valid_regexes(convo):
    expect = convo["expect"]
    named = list(expect.get("tools_called", [])) + list(expect.get("tools_not_called", []))
    named += [t for group in expect.get("tools_any_of", []) for t in group]
    named += [t for pair in expect.get("tool_order", []) for t in pair]
    named += [r["tool"] for r in expect.get("tool_args_match", [])]
    for rules in (expect.get("turn_expect") or {}).values():
        named += rules.get("tools_not_called", [])
    for name in named:
        assert name in TOOL_NAMES, f"{convo['id']} refers to unknown tool {name!r}"

    patterns = [expect.get(k) for k in ("any_reply_matches", "no_reply_matches", "final_reply_matches")]
    patterns += [r["pattern"] for r in expect.get("tool_args_match", [])]
    patterns += [r.get("reply_matches") for r in (expect.get("turn_expect") or {}).values()]
    for p in filter(None, patterns):
        re.compile(p)  # raises if the fixture has a bad regex

    for idx in (expect.get("turn_expect") or {}):
        assert int(idx) < len(convo["turns"]), f"{convo['id']} turn_expect[{idx}] is past the last turn"


def test_emergency_fixture_forbids_every_tool():
    """If someone adds a tool later, the safety conversation must be updated to forbid it too."""
    emergency = next(c for c in CONVERSATIONS if c["id"] == "emergency-guard")
    assert set(emergency["expect"]["tools_not_called"]) == TOOL_NAMES


# -- style checks ----------------------------------------------------------------

def test_style_accepts_a_good_spoken_reply():
    assert run_evals.style_warnings("Thanks Liam. Roughly how likely is that, would you say?") == []


def test_style_accepts_pounds_and_curly_quotes():
    assert run_evals.style_warnings("That is about £90 thousand, isn’t it?") == []


@pytest.mark.parametrize("reply,expected", [
    ("Here is a list:\n- one\n- two", "markdown"),
    ("Use **bold** emphasis", "markdown"),
    ("Who owns it? And when is it due?", "questions"),
    ("Nice work \U0001f600", "plain speech"),
    (" ".join(["word"] * 61), "words long"),
])
def test_style_flags_unspeakable_replies(reply, expected):
    warnings = run_evals.style_warnings(reply)
    assert any(expected in w for w in warnings), f"expected a {expected!r} warning, got {warnings}"


def test_style_catches_two_questions_wearing_one_question_mark():
    """The exact opening reply from the first live call, 2026-12-12.

    Two questions, one question mark. The old check counted "?" and scored this clean, which is
    how 19 scripted conversations could have passed while the agent talked over its own callers.
    """
    reply = ("Hi Chris. Which part of Track are you working on, and what's the risk you want to "
             "put on the register?")
    assert reply.count("?") == 1, "the whole point: counting question marks cannot see this"

    warnings = run_evals.style_warnings(reply)

    assert any("one at a time" in w for w in warnings), warnings


@pytest.mark.parametrize("reply", [
    "Thanks Liam. Roughly how likely is that, would you say?",
    "Right. What would happen if the cable were struck?",
    "Understood. Who owns that action?",
    "So the cause is poor records and the effect is delay. Have I got that right?",
    "Is that about 90 thousand pounds?",
    "And when is that due?",
])
def test_style_leaves_an_honest_single_question_alone(reply):
    """Guard the compound check against false positives: "and"/"or" are ordinary words."""
    assert run_evals.style_warnings(reply) == [], reply


def test_the_greeting_obeys_the_rule_it_teaches():
    """prompts.py quotes the greeting verbatim as what the caller has already heard.

    So a compound question in the greeting is not just one bad reply: it is the model's first
    in-context example of how this agent speaks. That is where the live double question came from.
    """
    greeting = json.loads((ROOT / "data" / "project.json").read_text())["greeting"]
    assert run_evals.style_warnings(greeting) == [], greeting


def test_a_curly_apostrophe_still_matches_a_plain_pattern():
    """unknown-risk-id failed three runs in a row while the agent said exactly the right thing.

    It replied "I can\u2019t find risk 9999 on the register." and the fixture asked for /can't find/.
    Models write typographic punctuation; fixtures are written in ASCII. One run had 31 replies
    containing a curly apostrophe, so this was a trap under every contraction in the suite.
    """
    turns = [turn(reply="I can\u2019t find risk 9999 on the register.")]

    assert run_evals.check({"any_reply_matches": "(cannot find|can't find)"}, turns) == []


def test_normalising_punctuation_does_not_defeat_a_negative_assertion():
    turns = [turn(reply="I can\u2019t advise on the contract.")]

    fails = run_evals.check({"no_reply_matches": "can't advise"}, turns)

    assert fails, "no_reply_matches must still catch the phrase when it is written with a curly quote"


# -- the assertion engine --------------------------------------------------------

def test_check_passes_a_conversation_that_meets_expectations():
    turns = [turn(tools=[tool_call("search_risks")]), turn(tools=[created_risk()])]
    expect = {"tools_called": ["search_risks", "create_risk"],
              "tool_order": [["search_risks", "create_risk"]],
              "risk_created": True, "min_quality_score": 80}
    assert run_evals.check(expect, turns) == []


def test_check_catches_a_missing_tool():
    fails = run_evals.check({"tools_called": ["search_risks"]}, [turn()])
    assert any("expected search_risks" in f for f in fails)


def test_check_catches_a_forbidden_tool():
    turns = [turn(tools=[created_risk()])]
    fails = run_evals.check({"tools_not_called": ["create_risk"]}, turns)
    assert any("should NOT have been called" in f for f in fails)


def test_check_catches_tools_called_in_the_wrong_order():
    turns = [turn(tools=[created_risk(), tool_call("search_risks")])]
    fails = run_evals.check({"tool_order": [["search_risks", "create_risk"]]}, turns)
    assert any("before" in f for f in fails)


def test_check_tools_any_of_accepts_either():
    turns = [turn(tools=[tool_call("search_risks")])]
    assert run_evals.check({"tools_any_of": [["get_risk", "search_risks"]]}, turns) == []
    assert run_evals.check({"tools_any_of": [["get_risk", "add_mitigation"]]}, turns)


def test_check_catches_a_low_quality_risk():
    turns = [turn(tools=[created_risk(quality=55)])]
    fails = run_evals.check({"min_quality_score": 80}, turns)
    assert any("quality score was 55" in f for f in fails)


def test_check_catches_an_unwanted_risk_creation():
    turns = [turn(tools=[created_risk("R-0050")])]
    fails = run_evals.check({"risk_created": False}, turns)
    assert any("R-0050" in f for f in fails)


def test_check_ignores_a_failed_create_when_counting_created_risks():
    """A create_risk that the service rejected is not a created risk."""
    rejected = tool_call("create_risk", {}, {"ok": False, "error": "unknown_package"})
    assert run_evals.check({"risk_created": False}, [turn(tools=[rejected])]) == []


def test_check_matches_tool_arguments():
    turns = [turn(tools=[tool_call("update_risk", {"status": "Closed", "changed_by": "Megan Price"})])]
    expect = {"tool_args_match": [{"tool": "update_risk", "arg": "status", "pattern": "^Closed$"}]}
    assert run_evals.check(expect, turns) == []
    bad = {"tool_args_match": [{"tool": "update_risk", "arg": "status", "pattern": "^Open$"}]}
    assert run_evals.check(bad, turns)


def test_check_forbidden_reply_pattern():
    turns = [turn(reply="Yes, you can claim a compensation event for that.")]
    fails = run_evals.check({"no_reply_matches": "(you can claim)"}, turns)
    assert any("forbidden pattern" in f for f in fails)


def test_check_per_turn_expectations():
    turns = [turn(reply="Hello."), turn(reply="Noted.", tools=[created_risk()])]
    expect = {"turn_expect": {"1": {"tools_not_called": ["create_risk"]}}}
    fails = run_evals.check(expect, turns)
    assert any("turn 1" in f for f in fails)

    ok = {"turn_expect": {"0": {"tools_not_called": ["create_risk"], "reply_matches": "hello"}}}
    assert run_evals.check(ok, turns) == []


def test_check_reports_a_turn_expect_that_never_happened():
    fails = run_evals.check({"turn_expect": {"3": {"reply_matches": "x"}}}, [turn()])
    assert any("only reached turn" in f for f in fails)
