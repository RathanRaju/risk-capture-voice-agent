"""Tool definitions the LLM can call (step 4 of the workflow) and a safe dispatcher."""

from __future__ import annotations

import logging

from .risk import RiskService

log = logging.getLogger(__name__)

_MITIGATIONS = {
    "type": "array",
    "description": "Mitigation actions agreed on the call.",
    "items": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "description": "What will be done to reduce the risk."},
            "owner": {"type": "string", "description": "Named person doing it."},
            "due_date": {"type": "string", "description": "YYYY-MM-DD"},
        },
        "required": ["action"],
    },
}

_RISK_FIELDS = {
    "title": {"type": "string", "description": "Short title, 4 to 10 words."},
    "cause": {"type": "string", "description": "Why it might happen: the existing fact or condition."},
    "event": {"type": "string", "description": "What might happen: the uncertain event."},
    "effect": {"type": "string", "description": "The consequence if it happens, as specific as the caller can be."},
    "package": {"type": "string", "description": "Package code or name, e.g. CIV or Civils and Structures."},
    "category": {"type": "string", "description": "One of the project risk categories."},
    "owner": {"type": "string", "description": "Named person who owns the risk."},
    "likelihood": {"type": "integer", "description": "1 to 5 on the project likelihood scale."},
    "cost_impact": {"type": "integer", "description": "1 to 5 on the project cost impact scale."},
    "time_impact": {"type": "integer", "description": "1 to 5 on the project time impact scale."},
    "cost_exposure_gbp": {"type": "number", "description": "Most likely cost in pounds if it happens, if known."},
    "delay_weeks": {"type": "number", "description": "Most likely delay in weeks if it happens, if known."},
    "proximity_date": {"type": "string", "description": "When it could happen, YYYY-MM-DD."},
    "early_warning_candidate": {"type": "boolean",
                                "description": "True if the caller agrees to flag it for the commercial team as a "
                                               "possible NEC early warning."},
}

TOOLS: list[dict] = [
    {
        "name": "search_risks",
        "description": (
            "Search the open risk register for similar risks. Call this once you know roughly what the risk is "
            "and BEFORE creating a new one, to avoid duplicates. Also use it when the caller wants to update "
            "a risk but doesn't know the ID. Use 3 to 8 key words (things, places, activities)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Key words, e.g. 'gas main diversion excavation station'."},
                "package": {"type": "string", "description": "Optional package code or name to boost matches."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "check_risk_quality",
        "description": (
            "Score a draft risk against the project's risk quality rubric (out of 100) without saving it. "
            "Returns the score, what's missing with the question to ask, warnings, the risk rating, a one "
            "sentence cause-event-effect summary, and whether to suggest an early warning flag. "
            "Call it once you have the cause, event and effect, and again after filling gaps."
        ),
        "parameters": {"type": "object",
                       "properties": {**_RISK_FIELDS, "mitigations": _MITIGATIONS}},
    },
    {
        "name": "create_risk",
        "description": (
            "Save a NEW risk to the register. Only call after search_risks found no duplicate and the caller "
            "has said yes to your read-back. Returns the new risk ID and anything still missing."
        ),
        "parameters": {
            "type": "object",
            "properties": {"raised_by": {"type": "string", "description": "Name of the person on the call."},
                           **_RISK_FIELDS, "mitigations": _MITIGATIONS},
            "required": ["raised_by", "event", "package"],
        },
    },
    {
        "name": "get_risk",
        "description": "Get a risk's full details, mitigation actions and recent history by its ID, e.g. R-0012 or 12.",
        "parameters": {"type": "object", "properties": {"risk_id": {"type": "string"}}, "required": ["risk_id"]},
    },
    {
        "name": "update_risk",
        "description": (
            "Change fields on an EXISTING risk (scores, owner, dates, wording, status Open/Closed, early warning "
            "flag). Pass only what changes. Every change is logged with who made it. Confirm with the caller first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "risk_id": {"type": "string"},
                "changed_by": {"type": "string", "description": "Name of the person on the call."},
                "note": {"type": "string", "description": "Why it changed, in the caller's words."},
                **_RISK_FIELDS,
                "status": {"type": "string", "enum": ["Open", "Closed"]},
            },
            "required": ["risk_id", "changed_by"],
        },
    },
    {
        "name": "raise_early_warning",
        "description": (
            "Record that the caller is giving an early warning about a matter (NEC early warning, contract "
            "clause 15). Only call it after the caller has clearly agreed to give one; offer it, don't assume. "
            "Pass risk_id when the matter is already a risk on the register, so the two are linked. This only "
            "records the notification and tells the caller who it goes to. Never tell the caller whether a "
            "warning is required, what it entitles anyone to, or whether it is a compensation event."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "matter": {"type": "string",
                           "description": "The matter being notified, in one sentence in the caller's words."},
                "raised_by": {"type": "string", "description": "Name of the person giving the early warning."},
                "risk_id": {"type": "string",
                            "description": "The related risk, e.g. R-0035, if it is already on the register."},
                "effects": {
                    "type": "array",
                    "description": ("Which of the contract's matters this could cause, copied from the list in "
                                    "your instructions. Pass only the ones the caller actually said."),
                    "items": {"type": "string"},
                },
                "notified_to": {"type": "string",
                                "description": "Who it is being given to. Leave out for the Project Manager."},
                "meeting_date": {"type": "string",
                                 "description": "The early warning meeting it should go to, YYYY-MM-DD."},
            },
            "required": ["matter", "raised_by"],
        },
    },
    {
        "name": "add_mitigation",
        "description": "Add a mitigation action to an existing risk, with a named owner and a due date.",
        "parameters": {
            "type": "object",
            "properties": {
                "risk_id": {"type": "string"},
                "action": {"type": "string"},
                "owner": {"type": "string"},
                "due_date": {"type": "string", "description": "YYYY-MM-DD, today or later."},
                "added_by": {"type": "string", "description": "Name of the person on the call."},
            },
            "required": ["risk_id", "action"],
        },
    },
]

TOOL_NAMES = {t["name"] for t in TOOLS}
_ALLOWED = {t["name"]: set(t["parameters"].get("properties", {})) for t in TOOLS}


class ToolExecutor:
    """Runs a tool call by name against the RiskService and always returns a dict."""

    def __init__(self, service: RiskService):
        self.service = service

    def __call__(self, name: str, args: dict) -> dict:
        if name not in TOOL_NAMES:
            return {"ok": False, "error": "unknown_tool", "message": f"No tool called {name}."}
        clean = {k: v for k, v in (args or {}).items() if k in _ALLOWED[name] and v not in (None, "", [])}
        try:
            result = getattr(self.service, name)(**clean)
        except TypeError as e:
            result = {"ok": False, "error": "bad_arguments", "message": str(e)}
        except Exception as e:  # a tool must never crash the call
            log.exception("Tool %s failed", name)
            result = {"ok": False, "error": "internal_error", "message": f"{type(e).__name__}: {e}"}
        log.info("tool %s(%s) -> ok=%s", name, clean, result.get("ok"))
        return result
