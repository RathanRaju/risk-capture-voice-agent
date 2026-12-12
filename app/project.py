"""Project reference data: packages, categories, people, scoring scales and the risk rating."""

from __future__ import annotations

import json
import re
from pathlib import Path


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", str(s or "").lower()).strip()


class Project:
    def __init__(self, config: dict):
        self.c = config
        self.name = config["project_name"]
        self.packages = {p["code"]: p["name"] for p in config["packages"]}
        self.categories = list(config["categories"])
        self.people = config.get("people", [])
        self.red = config["rating_thresholds"]["red"]
        self.amber = config["rating_thresholds"]["amber"]
        self.quality_good = config["quality_thresholds"]["good"]
        self.quality_fair = config["quality_thresholds"]["fair"]
        self.likelihood_midpoints = {int(k): float(v) for k, v in config.get("likelihood_midpoints", {}).items()}
        self.early_warning_window_days = int(config.get("early_warning_window_days", 28))
        # NEC4 ECC clause 15.1: the four matters an early warning is given for. Held as data so the
        # wording can follow the contract in use; the agent reads them out, it does not interpret them.
        self.early_warning_matters = list(config.get("early_warning_matters", []))
        self.early_warning_response_days = int(config.get("early_warning_response_days", 7))
        self.early_warning_notify_role = config.get("early_warning_notify_role", "Project Manager")

    @classmethod
    def load(cls, path: str | Path) -> "Project":
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f))

    # -- lookups that forgive how people say things on the phone -------------
    def resolve_package(self, value: str | None) -> str | None:
        """'CIV', 'civils', 'Civils and Structures' -> 'CIV'."""
        if not value:
            return None
        v = _norm(value)
        for code, name in self.packages.items():
            if v == code.lower() or v == _norm(name):
                return code
        for code, name in self.packages.items():
            n = _norm(name)
            if v and (v in n or n in v or n.split()[0].startswith(v.split()[0][:5])):
                return code
        return None

    def resolve_category(self, value: str | None) -> str | None:
        if not value:
            return None
        v = _norm(value)
        for cat in self.categories:
            if v == _norm(cat):
                return cat
        for cat in self.categories:
            c = _norm(cat)
            if v and (v in c or c in v or c.split()[0] == v.split()[0]):
                return cat
        return None

    def resolve_person(self, value: str | None) -> str | None:
        """Expand a unique first name or surname to the full name; otherwise keep what was said."""
        if not value:
            return None
        v = _norm(value)
        exact = [p["name"] for p in self.people if _norm(p["name"]) == v]
        if exact:
            return exact[0]
        partial = [p["name"] for p in self.people if v in _norm(p["name"]).split()]
        if len(partial) == 1:
            return partial[0]
        return str(value).strip().title() if str(value).strip().islower() else str(value).strip()

    def is_known_person(self, name: str | None) -> bool:
        return bool(name) and any(_norm(p["name"]) == _norm(name) for p in self.people)

    # -- scoring ----------------------------------------------------------------
    def risk_score(self, likelihood, cost_impact, time_impact) -> int | None:
        impacts = [i for i in (cost_impact, time_impact) if i]
        if not likelihood or not impacts:
            return None
        return int(likelihood) * max(int(i) for i in impacts)

    def rating(self, score: int | None) -> str | None:
        if score is None:
            return None
        if score >= self.red:
            return "Red"
        if score >= self.amber:
            return "Amber"
        return "Green"

    def quality_grade(self, quality: int) -> str:
        if quality >= self.quality_good:
            return "Good"
        if quality >= self.quality_fair:
            return "Fair"
        return "Poor"
