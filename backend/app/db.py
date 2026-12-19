import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional
import os

import os

DB_PATH = os.environ.get("SQLITE_DB_PATH") or (
    "/tmp/sentinel.db" if os.environ.get("VERCEL") else "sentinel.db"
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS zones (
    zone_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    min_x REAL NOT NULL,
    max_x REAL NOT NULL,
    min_y REAL NOT NULL,
    max_y REAL NOT NULL,
    restricted_after_hours INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS frames (
    frame_id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    frame_index INTEGER NOT NULL,
    image_ref TEXT,
    caption TEXT NOT NULL,
    detections_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telemetry (
    telemetry_id INTEGER PRIMARY KEY AUTOINCREMENT,
    frame_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    drone_x REAL NOT NULL,
    drone_y REAL NOT NULL,
    altitude_m REAL NOT NULL,
    heading_deg REAL NOT NULL,
    gimbal_pitch_deg REAL NOT NULL,
    gimbal_yaw_deg REAL NOT NULL,
    camera_fov_deg REAL NOT NULL,
    docked INTEGER NOT NULL,
    battery_pct REAL NOT NULL,
    wind_mps REAL NOT NULL,
    gps_drift_m REAL NOT NULL,
    is_simulated INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (frame_id) REFERENCES frames(frame_id)
);

CREATE TABLE IF NOT EXISTS zone_coverage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    frame_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    zone_id TEXT NOT NULL,
    coverage_ratio REAL NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('OBSERVED_CLEAR', 'OBSERVED_ACTIVITY', 'NOT_OBSERVED')),
    confidence REAL NOT NULL,
    UNIQUE(frame_id, zone_id)
);

CREATE TABLE IF NOT EXISTS tracks (
    track_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    canonical_label TEXT NOT NULL,
    attributes TEXT,
    zone_id TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    dwell_seconds REAL NOT NULL,
    frame_ids_json TEXT NOT NULL,
    ground_truth_object_id TEXT
);

CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    zone_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    confidence REAL NOT NULL,
    evidence_frame_ids_json TEXT NOT NULL,
    track_id TEXT
);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('security', 'safety', 'operational', 'data_integrity')),
    severity TEXT NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical')),
    rule_id TEXT NOT NULL,
    zone_id TEXT,
    message TEXT NOT NULL,
    recommendation TEXT,
    confidence REAL NOT NULL,
    evidence_frame_ids_json TEXT NOT NULL,
    tier2_invoked INTEGER NOT NULL DEFAULT 0,
    ground_truth_label TEXT
);
"""


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Optional[Path] = None) -> None:
    with get_connection(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.commit()


def reset_db(db_path: Optional[Path] = None) -> None:
    path = db_path or DB_PATH
    if path.exists():
        path.unlink()
    init_db(path)


def fetch_all(query: str, params: tuple = (), db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def fetch_one(query: str, params: tuple = (), db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    with get_connection(db_path) as conn:
        row = conn.execute(query, params).fetchone()
        return dict(row) if row else None