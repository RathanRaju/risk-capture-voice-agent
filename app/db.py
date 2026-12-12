"""SQLite storage: Risk Register, Mitigation Register, Early Warning Register and change history.

Every table is CREATE TABLE IF NOT EXISTS, so init_schema can run against an existing database and
pick up new tables without a migration step.
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS risks (
    risk_id                 TEXT PRIMARY KEY,          -- R-0001
    title                   TEXT NOT NULL,
    package                 TEXT,                      -- package code, e.g. CIV
    category                TEXT,
    cause                   TEXT NOT NULL DEFAULT '',
    event                   TEXT NOT NULL DEFAULT '',
    effect                  TEXT NOT NULL DEFAULT '',
    owner                   TEXT NOT NULL DEFAULT '',
    raised_by               TEXT NOT NULL DEFAULT '',
    raised_date             TEXT NOT NULL,             -- YYYY-MM-DD
    likelihood              INTEGER,                   -- 1-5
    cost_impact             INTEGER,                   -- 1-5
    time_impact             INTEGER,                   -- 1-5
    risk_score              INTEGER,                   -- likelihood x max(impact)
    rating                  TEXT,                      -- Red | Amber | Green
    cost_exposure_gbp       REAL,                      -- most likely cost if it happens
    delay_weeks             REAL,                      -- most likely delay if it happens
    proximity_date          TEXT,
    status                  TEXT NOT NULL DEFAULT 'Open',   -- Open | Closed
    early_warning_candidate INTEGER NOT NULL DEFAULT 0,     -- flag for the commercial team (NEC early warning)
    quality_score           INTEGER NOT NULL DEFAULT 0,     -- 0-100, see app/quality.py
    quality_grade           TEXT,
    quality_missing         TEXT,                      -- JSON list of what's missing
    source                  TEXT NOT NULL DEFAULT 'voice',  -- voice | seed | api
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mitigations (
    action_id       TEXT PRIMARY KEY,                  -- A-0001
    risk_id         TEXT NOT NULL REFERENCES risks(risk_id),
    action          TEXT NOT NULL,
    owner           TEXT NOT NULL DEFAULT '',
    due_date        TEXT,
    status          TEXT NOT NULL DEFAULT 'Open',      -- Open | Complete
    completed_date  TEXT,
    created_date    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS early_warnings (
    ew_id             TEXT PRIMARY KEY,               -- EW-0001
    risk_id           TEXT REFERENCES risks(risk_id), -- NULL: not every early warning has a register entry
    matter            TEXT NOT NULL,                  -- the matter notified, in the caller's words
    effects           TEXT NOT NULL DEFAULT '[]',     -- JSON list of the clause 15.1 matters it could cause
    raised_by         TEXT NOT NULL DEFAULT '',
    notified_to       TEXT NOT NULL DEFAULT '',       -- usually the Project Manager
    notified_date     TEXT NOT NULL,                  -- YYYY-MM-DD, when the warning was given
    response_due_date TEXT,                           -- project's own target, NOT a contractual deadline
    meeting_date      TEXT,                           -- the early warning meeting it goes to
    status            TEXT NOT NULL DEFAULT 'Open',   -- Open | Closed
    closed_date       TEXT,
    outcome           TEXT NOT NULL DEFAULT '',       -- what was decided, once closed
    source            TEXT NOT NULL DEFAULT 'voice',  -- voice | seed | api
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS early_warning_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ew_id       TEXT NOT NULL REFERENCES early_warnings(ew_id),
    changed_at  TEXT NOT NULL,
    changed_by  TEXT NOT NULL DEFAULT '',
    field       TEXT NOT NULL,
    old_value   TEXT,
    new_value   TEXT,
    note        TEXT
);

CREATE TABLE IF NOT EXISTS risk_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    risk_id     TEXT NOT NULL REFERENCES risks(risk_id),
    changed_at  TEXT NOT NULL,
    changed_by  TEXT NOT NULL DEFAULT '',
    field       TEXT NOT NULL,
    old_value   TEXT,
    new_value   TEXT,
    note        TEXT
);

CREATE INDEX IF NOT EXISTS idx_risks_package ON risks (package, status);
CREATE INDEX IF NOT EXISTS idx_mitigations_risk ON mitigations (risk_id);
CREATE INDEX IF NOT EXISTS idx_history_risk ON risk_history (risk_id);
CREATE INDEX IF NOT EXISTS idx_ew_risk ON early_warnings (risk_id);
CREATE INDEX IF NOT EXISTS idx_ew_status ON early_warnings (status, response_due_date);
CREATE INDEX IF NOT EXISTS idx_ew_history ON early_warning_history (ew_id);
"""


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(db_path: str) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))
