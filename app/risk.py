"""Risk register service: everything the agent can do, as plain Python returning JSON-friendly dicts.

Tools the LLM calls (see app/tools.py): search_risks, check_risk_quality, create_risk, get_risk,
update_risk, add_mitigation. The dashboard and Power BI exports use list_risks, kpis and export_rows.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .db import connect, init_schema, read_csv
from .project import Project
from .quality import score_risk
from .similarity import match_score, tokens

EDITABLE_FIELDS = ["title", "cause", "event", "effect", "owner", "category", "likelihood", "cost_impact",
                   "time_impact", "cost_exposure_gbp", "delay_weeks", "proximity_date", "status",
                   "early_warning_candidate"]


class RiskError(Exception):
    def __init__(self, code: str, message: str, **extra):
        super().__init__(message)
        self.code, self.message, self.extra = code, message, extra

    def to_dict(self) -> dict:
        return {"ok": False, "error": self.code, "message": self.message, **self.extra}


def normalise_risk_id(value) -> str:
    """'R-0061', 'r61', 'risk 61', '0061', '61' -> 'R-0061'."""
    digits = re.sub(r"\D", "", str(value or ""))
    if not digits:
        raise RiskError("invalid_risk_id", f"'{value}' isn't a risk ID. IDs look like R-0061.")
    return f"R-{int(digits):04d}"


def spoken_risk_id(risk_id: str) -> str:
    return f"R {int(risk_id.split('-')[1])}"


def _iso_date(value, field: str) -> str | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value).strip()).isoformat()
    except ValueError:
        raise RiskError("invalid_date", f"{field} must be a date like 2027-01-31, not '{value}'.") from None


def _score_1_5(value, field: str) -> int | None:
    if value in (None, ""):
        return None
    try:
        v = int(float(value))
    except (TypeError, ValueError):
        raise RiskError("invalid_score", f"{field} must be a whole number from 1 to 5.") from None
    if not 1 <= v <= 5:
        raise RiskError("invalid_score", f"{field} must be from 1 to 5, not {v}.")
    return v


def _number(value, field: str) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(str(value).replace("£", "").replace(",", "").strip())
    except ValueError:
        raise RiskError("invalid_number", f"{field} must be a number.") from None


class RiskService:
    def __init__(self, db_path: str | Path, project: Project, seed_dir: str | Path | None = None,
                 now_fn: Callable[[], datetime] | None = None):
        self.db_path = str(db_path)
        self.p = project
        self.tz = ZoneInfo(project.c.get("timezone", "Europe/London"))
        self._now_fn = now_fn
        init_schema(self.db_path)
        if seed_dir:
            self._seed_if_empty(Path(seed_dir))

    # -- time -------------------------------------------------------------------
    def now(self) -> datetime:
        return self._now_fn() if self._now_fn else datetime.now(self.tz)

    def today(self) -> date:
        return self.now().date()

    def _stamp(self) -> str:
        return self.now().isoformat(timespec="seconds")

    # -- shaping a risk ---------------------------------------------------------
    def _normalise(self, f: dict, partial: bool = False) -> dict:
        """Clean up whatever the LLM passed: resolve names, check scales and dates."""
        d = {}
        for key in ("title", "cause", "event", "effect"):
            if key in f and f[key] is not None:
                d[key] = str(f[key]).strip()
        if "package" in f and f["package"]:
            code = self.p.resolve_package(f["package"])
            if not code:
                raise RiskError("unknown_package", f"Package '{f['package']}' isn't recognised.",
                                packages=[f"{c} ({n})" for c, n in self.p.packages.items()])
            d["package"] = code
        if "category" in f and f["category"]:
            d["category"] = self.p.resolve_category(f["category"]) or ""
            if not d["category"]:
                raise RiskError("unknown_category", f"Category '{f['category']}' isn't recognised.",
                                categories=self.p.categories)
        for key in ("owner", "raised_by"):
            if key in f and f[key] is not None:
                d[key] = self.p.resolve_person(f[key]) or ""
        for key in ("likelihood", "cost_impact", "time_impact"):
            if key in f:
                d[key] = _score_1_5(f[key], key)
        for key in ("cost_exposure_gbp", "delay_weeks"):
            if key in f:
                d[key] = _number(f[key], key)
        if "proximity_date" in f:
            d["proximity_date"] = _iso_date(f["proximity_date"], "proximity_date")
        if "status" in f and f["status"]:
            s = str(f["status"]).strip().title()
            if s not in ("Open", "Closed"):
                raise RiskError("invalid_status", "Status must be Open or Closed.")
            d["status"] = s
        if "early_warning_candidate" in f and f["early_warning_candidate"] is not None:
            d["early_warning_candidate"] = 1 if str(f["early_warning_candidate"]).lower() in ("1", "true", "yes") else 0
        if "mitigations" in f and f["mitigations"]:
            d["mitigations"] = [
                {"action": str(m.get("action", "")).strip(),
                 "owner": self.p.resolve_person(m.get("owner")) or "",
                 "due_date": _iso_date(m.get("due_date"), "mitigation due_date")}
                for m in f["mitigations"] if isinstance(m, dict)
            ]
        return d

    def _evaluate(self, d: dict) -> dict:
        score = self.p.risk_score(d.get("likelihood"), d.get("cost_impact"), d.get("time_impact"))
        quality = score_risk(d, self.p, today=self.today())
        prox = d.get("proximity_date")
        days_to = (date.fromisoformat(prox) - self.today()).days if prox else None
        big_impact = max(d.get("cost_impact") or 0, d.get("time_impact") or 0) >= 3
        return {
            "risk_score": score,
            "rating": self.p.rating(score),
            **quality,
            "early_warning_suggested": bool(days_to is not None and days_to <= self.p.early_warning_window_days
                                            and big_impact),
        }

    def _summary_sentence(self, d: dict) -> str:
        def lower_first(s: str) -> str:
            s = s.strip().rstrip(".")
            if not s:
                return s
            # keep acronyms and names like "OLE" or "Network" + capital letter intact
            return s if len(s) > 1 and s[1].isupper() else s[0].lower() + s[1:]

        parts = []
        if d.get("cause"):
            parts.append(f"Because {lower_first(d['cause'])}")
        if d.get("event"):
            parts.append(f"there is a risk that {lower_first(d['event'])}")
        if d.get("effect"):
            parts.append(f"which would result in {lower_first(d['effect'])}")
        s = ", ".join(parts)
        return (s[0].upper() + s[1:] + ".") if s else ""

    # -- db helpers -------------------------------------------------------------
    def _next_id(self, conn, table: str, col: str, prefix: str) -> str:
        row = conn.execute(f"SELECT MAX(CAST(SUBSTR({col}, 3) AS INTEGER)) AS n FROM {table}").fetchone()
        return f"{prefix}-{(row['n'] or 0) + 1:04d}"

    def _mitigations(self, conn, risk_id: str) -> list[dict]:
        rows = conn.execute("SELECT * FROM mitigations WHERE risk_id = ? ORDER BY action_id", (risk_id,)).fetchall()
        today = self.today().isoformat()
        return [{**dict(r), "overdue": r["status"] == "Open" and bool(r["due_date"]) and r["due_date"] < today}
                for r in rows]

    def _draft_from_db(self, conn, risk_id: str) -> dict:
        row = conn.execute("SELECT * FROM risks WHERE risk_id = ?", (risk_id,)).fetchone()
        if not row:
            raise RiskError("not_found", f"No risk {risk_id} on the register.")
        d = dict(row)
        d["mitigations"] = [{"action": m["action"], "owner": m["owner"], "due_date": m["due_date"]}
                            for m in self._mitigations(conn, risk_id)]
        return d

    def _rescore(self, conn, risk_id: str) -> dict:
        d = self._draft_from_db(conn, risk_id)
        ev = self._evaluate(d)
        conn.execute("UPDATE risks SET risk_score=?, rating=?, quality_score=?, quality_grade=?, quality_missing=?, "
                     "updated_at=? WHERE risk_id=?",
                     (ev["risk_score"], ev["rating"], ev["quality_score"], ev["quality_grade"],
                      json.dumps(ev["missing"]), self._stamp(), risk_id))
        return ev

    def _history(self, conn, risk_id, changed_by, field, old, new, note=None):
        conn.execute("INSERT INTO risk_history (risk_id, changed_at, changed_by, field, old_value, new_value, note) "
                     "VALUES (?,?,?,?,?,?,?)",
                     (risk_id, self._stamp(), changed_by or "", field,
                      None if old is None else str(old), None if new is None else str(new), note))

    def _public(self, row, conn=None, with_details: bool = False) -> dict:
        r = dict(row)
        out = {
            "risk_id": r["risk_id"], "risk_id_spoken": spoken_risk_id(r["risk_id"]), "title": r["title"],
            "package": r["package"], "package_name": self.p.packages.get(r["package"] or "", ""),
            "category": r["category"], "owner": r["owner"], "status": r["status"],
            "likelihood": r["likelihood"], "cost_impact": r["cost_impact"], "time_impact": r["time_impact"],
            "risk_score": r["risk_score"], "rating": r["rating"],
            "quality_score": r["quality_score"], "quality_grade": r["quality_grade"],
            "proximity_date": r["proximity_date"], "raised_date": r["raised_date"], "raised_by": r["raised_by"],
            "early_warning_candidate": bool(r["early_warning_candidate"]), "source": r["source"],
        }
        if with_details:
            out.update({"cause": r["cause"], "event": r["event"], "effect": r["effect"],
                        "summary": self._summary_sentence(r),
                        "cost_exposure_gbp": r["cost_exposure_gbp"], "delay_weeks": r["delay_weeks"],
                        "quality_missing": json.loads(r["quality_missing"] or "[]")})
            if conn is not None:
                out["mitigations"] = self._mitigations(conn, r["risk_id"])
                out["history"] = [dict(h) for h in conn.execute(
                    "SELECT changed_at, changed_by, field, old_value, new_value, note FROM risk_history "
                    "WHERE risk_id = ? ORDER BY id DESC LIMIT 10", (r["risk_id"],)).fetchall()]
        return out

    # -- seeding ----------------------------------------------------------------
    def _seed_if_empty(self, seed_dir: Path) -> None:
        conn = connect(self.db_path)
        try:
            if conn.execute("SELECT COUNT(*) FROM risks").fetchone()[0]:
                return
            risks = read_csv(seed_dir / "seed_risks.csv")
            actions = read_csv(seed_dir / "seed_mitigations.csv")
            if not risks:
                return
            conn.execute("BEGIN")
            stamp = self._stamp()
            for r in risks:
                vals = {k: (None if v == "" else v) for k, v in r.items()}
                conn.execute(
                    "INSERT INTO risks (risk_id, title, package, category, cause, event, effect, owner, raised_by, "
                    "raised_date, likelihood, cost_impact, time_impact, cost_exposure_gbp, delay_weeks, proximity_date, "
                    "status, early_warning_candidate, source, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (vals["risk_id"], vals["title"], vals["package"], vals["category"], vals["cause"] or "",
                     vals["event"] or "", vals["effect"] or "", vals["owner"] or "", vals["raised_by"] or "",
                     vals["raised_date"], vals["likelihood"], vals["cost_impact"], vals["time_impact"],
                     vals["cost_exposure_gbp"], vals["delay_weeks"], vals["proximity_date"], vals["status"] or "Open",
                     int(vals["early_warning_candidate"] or 0), vals["source"] or "seed",
                     vals["raised_date"] + "T09:00:00", stamp))
            for a in actions:
                vals = {k: (None if v == "" else v) for k, v in a.items()}
                conn.execute("INSERT INTO mitigations (action_id, risk_id, action, owner, due_date, status, "
                             "completed_date, created_date) VALUES (?,?,?,?,?,?,?,?)",
                             (vals["action_id"], vals["risk_id"], vals["action"], vals["owner"] or "",
                              vals["due_date"], vals["status"] or "Open", vals["completed_date"], vals["created_date"]))
            for r in risks:
                self._rescore(conn, r["risk_id"])
            conn.execute("COMMIT")
        finally:
            conn.close()

    # ==========================================================================
    # Tools
    # ==========================================================================

    def search_risks(self, query: str, package: str | None = None, include_closed: bool = False,
                     limit: int = 5) -> dict:
        q = tokens(query)
        if not q:
            return {"ok": False, "error": "empty_query", "message": "Give a few keywords to search for."}
        pkg = self.p.resolve_package(package) if package else None
        conn = connect(self.db_path)
        try:
            sql = "SELECT * FROM risks" + ("" if include_closed else " WHERE status = 'Open'")
            scored = []
            for row in conn.execute(sql).fetchall():
                text = " ".join(str(row[k] or "") for k in ("title", "cause", "event", "effect"))
                score, shared = match_score(q, tokens(text))
                if pkg and row["package"] == pkg:
                    score += 0.1
                if score >= 0.3:
                    scored.append((score, shared, row))
            scored.sort(key=lambda x: -x[0])
            matches = [{**self._public(row), "event": row["event"], "similarity": round(min(s, 1.0), 2),
                        "shared_keywords": shared} for s, shared, row in scored[: int(limit or 5)]]
            return {"ok": True, "count": len(matches), "matches": matches}
        finally:
            conn.close()

    def check_risk_quality(self, **draft) -> dict:
        try:
            d = self._normalise(draft)
        except RiskError as e:
            return e.to_dict()
        ev = self._evaluate(d)
        return {"ok": True, "draft": d, "summary": self._summary_sentence(d), **ev}

    def create_risk(self, raised_by: str, event: str, package: str, title: str | None = None, **fields) -> dict:
        try:
            d = self._normalise({"raised_by": raised_by, "event": event, "package": package, "title": title, **fields})
            if not d.get("event") or len(d["event"].split()) < 3:
                raise RiskError("missing_event", "Describe what could happen (the risk event) before saving.")
            if not d.get("raised_by"):
                raise RiskError("missing_raised_by", "Ask the caller's name before saving.")
            title_text = d.get("title") or " ".join(d["event"].split()[:8])
            ev = self._evaluate(d)
            conn = connect(self.db_path)
            try:
                conn.execute("BEGIN IMMEDIATE")
                risk_id = self._next_id(conn, "risks", "risk_id", "R")
                stamp = self._stamp()
                conn.execute(
                    "INSERT INTO risks (risk_id, title, package, category, cause, event, effect, owner, raised_by, "
                    "raised_date, likelihood, cost_impact, time_impact, risk_score, rating, cost_exposure_gbp, "
                    "delay_weeks, proximity_date, status, early_warning_candidate, quality_score, quality_grade, "
                    "quality_missing, source, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'Open',?,?,?,?,'voice',?,?)",
                    (risk_id, title_text, d["package"], d.get("category") or "", d.get("cause") or "", d["event"],
                     d.get("effect") or "", d.get("owner") or "", d["raised_by"], self.today().isoformat(),
                     d.get("likelihood"), d.get("cost_impact"), d.get("time_impact"), ev["risk_score"], ev["rating"],
                     d.get("cost_exposure_gbp"), d.get("delay_weeks"), d.get("proximity_date"),
                     d.get("early_warning_candidate", 0), ev["quality_score"], ev["quality_grade"],
                     json.dumps(ev["missing"]), stamp, stamp))
                for m in d.get("mitigations") or []:
                    if not m["action"]:
                        continue
                    action_id = self._next_id(conn, "mitigations", "action_id", "A")
                    conn.execute("INSERT INTO mitigations (action_id, risk_id, action, owner, due_date, status, "
                                 "created_date) VALUES (?,?,?,?,?, 'Open', ?)",
                                 (action_id, risk_id, m["action"], m["owner"], m["due_date"],
                                  self.today().isoformat()))
                self._history(conn, risk_id, d["raised_by"], "created", None, ev["quality_score"],
                              "Captured by voice agent")
                conn.execute("COMMIT")
                row = conn.execute("SELECT * FROM risks WHERE risk_id = ?", (risk_id,)).fetchone()
                return {"ok": True, "risk": self._public(row, conn, with_details=True),
                        "still_missing": ev["missing"]}
            finally:
                conn.close()
        except RiskError as e:
            return e.to_dict()

    def get_risk(self, risk_id: str) -> dict:
        try:
            rid = normalise_risk_id(risk_id)
            conn = connect(self.db_path)
            try:
                row = conn.execute("SELECT * FROM risks WHERE risk_id = ?", (rid,)).fetchone()
                if not row:
                    raise RiskError("not_found", f"No risk {rid} on the register.")
                return {"ok": True, "risk": self._public(row, conn, with_details=True)}
            finally:
                conn.close()
        except RiskError as e:
            return e.to_dict()

    def update_risk(self, risk_id: str, changed_by: str, note: str | None = None, **changes) -> dict:
        try:
            rid = normalise_risk_id(risk_id)
            unknown = set(changes) - set(EDITABLE_FIELDS)
            if unknown:
                raise RiskError("unknown_fields", f"Can't change: {', '.join(sorted(unknown))}.")
            d = self._normalise({k: v for k, v in changes.items() if v is not None})
            if not d and not note:
                raise RiskError("nothing_to_change", "Say what should change on the risk.")
            who = self.p.resolve_person(changed_by) or ""
            conn = connect(self.db_path)
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = conn.execute("SELECT * FROM risks WHERE risk_id = ?", (rid,)).fetchone()
                    if not row:
                        raise RiskError("not_found", f"No risk {rid} on the register.")
                    changed = []
                    for k, v in d.items():
                        if k == "mitigations":
                            continue
                        if row[k] != v:
                            conn.execute(f"UPDATE risks SET {k} = ? WHERE risk_id = ?", (v, rid))
                            self._history(conn, rid, who, k, row[k], v, note)
                            changed.append(k)
                    if note and not changed:
                        self._history(conn, rid, who, "note", None, None, note)
                    before = row["quality_score"]
                    ev = self._rescore(conn, rid)
                    if ev["quality_score"] != before:
                        self._history(conn, rid, who, "quality_score", before, ev["quality_score"])
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
                row = conn.execute("SELECT * FROM risks WHERE risk_id = ?", (rid,)).fetchone()
                return {"ok": True, "changed": changed, "risk": self._public(row, conn, with_details=True),
                        "still_missing": ev["missing"]}
            finally:
                conn.close()
        except RiskError as e:
            return e.to_dict()

    def add_mitigation(self, risk_id: str, action: str, owner: str | None = None, due_date: str | None = None,
                       added_by: str | None = None) -> dict:
        try:
            rid = normalise_risk_id(risk_id)
            if not action or len(str(action).split()) < 3:
                raise RiskError("missing_action", "Describe the mitigation action in a few words.")
            due = _iso_date(due_date, "due_date")
            if due and due < self.today().isoformat():
                raise RiskError("due_in_past", "The due date is in the past. Ask for a future date.")
            who = self.p.resolve_person(owner) or ""
            conn = connect(self.db_path)
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    if not conn.execute("SELECT 1 FROM risks WHERE risk_id = ?", (rid,)).fetchone():
                        raise RiskError("not_found", f"No risk {rid} on the register.")
                    action_id = self._next_id(conn, "mitigations", "action_id", "A")
                    conn.execute("INSERT INTO mitigations (action_id, risk_id, action, owner, due_date, status, "
                                 "created_date) VALUES (?,?,?,?,?, 'Open', ?)",
                                 (action_id, rid, str(action).strip(), who, due, self.today().isoformat()))
                    self._history(conn, rid, self.p.resolve_person(added_by) or "", "mitigation_added", None,
                                  action_id, str(action).strip())
                    ev = self._rescore(conn, rid)
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
                return {"ok": True, "action_id": action_id, "risk_id": rid, "owner": who, "due_date": due,
                        "quality_score": ev["quality_score"], "still_missing": ev["missing"]}
            finally:
                conn.close()
        except RiskError as e:
            return e.to_dict()

    # ==========================================================================
    # Dashboard, KPIs and exports (not exposed to the LLM)
    # ==========================================================================

    def list_risks(self, package: str | None = None, status: str | None = "Open", source: str | None = None) -> list:
        conn = connect(self.db_path)
        try:
            sql, params = "SELECT * FROM risks WHERE 1=1", []
            if package:
                sql += " AND package = ?"
                params.append(self.p.resolve_package(package) or package)
            if status:
                sql += " AND status = ?"
                params.append(status)
            if source:
                sql += " AND source = ?"
                params.append(source)
            rows = conn.execute(sql + " ORDER BY created_at DESC, risk_id DESC", params).fetchall()
            return [self._public(r, conn, with_details=True) for r in rows]
        finally:
            conn.close()

    def kpis(self) -> dict:
        conn = connect(self.db_path)
        try:
            today = self.today().isoformat()
            open_rows = conn.execute("SELECT * FROM risks WHERE status = 'Open'").fetchall()
            n = len(open_rows)
            ratings = {k: sum(1 for r in open_rows if r["rating"] == k) for k in ("Red", "Amber", "Green")}
            avg_q = round(sum(r["quality_score"] for r in open_rows) / n, 1) if n else 0
            good = sum(1 for r in open_rows if r["quality_grade"] == "Good")
            with_actions = {r[0] for r in conn.execute("SELECT DISTINCT risk_id FROM mitigations").fetchall()}
            overdue = conn.execute("SELECT COUNT(*) FROM mitigations m JOIN risks r ON r.risk_id = m.risk_id "
                                   "WHERE m.status = 'Open' AND m.due_date IS NOT NULL AND m.due_date < ? "
                                   "AND r.status = 'Open'", (today,)).fetchone()[0]
            expected = sum((r["cost_exposure_gbp"] or 0) * self.p.likelihood_midpoints.get(r["likelihood"] or 0, 0)
                           for r in open_rows)
            return {
                "open_risks": n, **{f"{k.lower()}_risks": v for k, v in ratings.items()},
                "unscored_risks": n - sum(ratings.values()),
                "avg_quality": avg_q, "pct_good_quality": round(100 * good / n) if n else 0,
                "poor_quality_risks": sum(1 for r in open_rows if r["quality_grade"] == "Poor"),
                "overdue_actions": overdue,
                "risks_without_mitigation": sum(1 for r in open_rows if r["risk_id"] not in with_actions),
                "early_warning_flags": sum(1 for r in open_rows if r["early_warning_candidate"]),
                "past_proximity": sum(1 for r in open_rows if r["proximity_date"] and r["proximity_date"] < today),
                "captured_by_voice": conn.execute("SELECT COUNT(*) FROM risks WHERE source = 'voice'").fetchone()[0],
                "expected_cost_gbp": round(expected),
            }
        finally:
            conn.close()

    def export_rows(self, table: str) -> list[dict]:
        """Flat tables for Power BI: risks, mitigations, history."""
        conn = connect(self.db_path)
        try:
            today = self.today().isoformat()
            if table == "risks":
                rows = []
                for r in conn.execute("SELECT * FROM risks ORDER BY risk_id").fetchall():
                    d = dict(r)
                    d["package_name"] = self.p.packages.get(d["package"] or "", "")
                    d["likelihood_pct"] = self.p.likelihood_midpoints.get(d["likelihood"] or 0)
                    d["expected_cost_gbp"] = round((d["cost_exposure_gbp"] or 0) * (d["likelihood_pct"] or 0))
                    rows.append(d)
                return rows
            if table == "mitigations":
                return [{**dict(m), "is_overdue": int(m["status"] == "Open" and bool(m["due_date"])
                                                      and m["due_date"] < today),
                         "days_overdue": max(0, (self.today() - date.fromisoformat(m["due_date"])).days)
                         if m["status"] == "Open" and m["due_date"] else 0}
                        for m in conn.execute("SELECT * FROM mitigations ORDER BY action_id").fetchall()]
            if table == "history":
                return [dict(h) for h in conn.execute("SELECT * FROM risk_history ORDER BY id").fetchall()]
            raise ValueError("table must be risks, mitigations or history")
        finally:
            conn.close()
