"""SQLite storage: Risk Register, Mitigation Register and a change history (audit trail)."""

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
