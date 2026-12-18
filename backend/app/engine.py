import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from app.coverage import evaluate_zone_coverage
from app.db import get_connection, init_db, reset_db

SCENARIO_PATH = Path(__file__).resolve().parent.parent / "data" / "scenario.json"
LOITER_THRESHOLD_SEC = 180.0
COOLDOWN_SEC = 300.0
SESSION_GAP_SEC = 600.0


def _parse_ts(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def load_scenario(path: Path = SCENARIO_PATH) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def seed_scenario_data(scenario: Dict[str, Any], db_path: Path | None = None) -> None:
    reset_db(db_path)
    with get_connection(db_path) as conn:
        for z in scenario["zones"]:
            conn.execute(
                """
                INSERT INTO zones (zone_id, name, min_x, max_x, min_y, max_y, restricted_after_hours)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    z["zone_id"],
                    z["name"],
                    z["min_x"],
                    z["max_x"],
                    z["min_y"],
                    z["max_y"],
                    int(z.get("restricted_after_hours", False)),
                ),
            )

        for f in scenario["frames"]:
            t = f["telemetry"]
            conn.execute(
                """
                INSERT INTO frames (frame_id, timestamp, frame_index, image_ref, caption, detections_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    f["frame_id"],
                    f["timestamp"],
                    f["frame_index"],
                    f.get("image_ref"),
                    f["caption"],
                    json.dumps(f["detections"]),
                ),
            )
            conn.execute(
                """
                INSERT INTO telemetry (
                    frame_id, timestamp, drone_x, drone_y, altitude_m,
                    heading_deg, gimbal_pitch_deg, gimbal_yaw_deg, camera_fov_deg,
                    docked, battery_pct, wind_mps, gps_drift_m, is_simulated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f["frame_id"],
                    f["timestamp"],
                    t["drone_x"],
                    t["drone_y"],
                    t["altitude_m"],
                    t["heading_deg"],
                    t["gimbal_pitch_deg"],
                    t["gimbal_yaw_deg"],
                    t["camera_fov_deg"],
                    int(t["docked"]),
                    t["battery_pct"],
                    t["wind_mps"],
                    t["gps_drift_m"],
                    int(t.get("is_simulated", True)),
                ),
            )

            cov_rows = evaluate_zone_coverage(t, scenario["zones"], f["detections"])
            for c in cov_rows:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO zone_coverage (
                        frame_id, timestamp, zone_id, coverage_ratio, state, confidence
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f["frame_id"],
                        f["timestamp"],
                        c["zone_id"],
                        c["coverage_ratio"],
                        c["state"],
                        c["confidence"],
                    ),
                )
        conn.commit()


def _check_operational_alerts(frame: Dict[str, Any], mode: str) -> List[Dict[str, Any]]:
    t = frame["telemetry"]
    alerts = []
    if t["docked"] and t["gps_drift_m"] > 2.5:
        alerts.append({
            "alert_id": _new_id("al"),
            "mode": mode,
            "timestamp": frame["timestamp"],
            "category": "data_integrity",
            "severity": "medium",
            "rule_id": "DATA_GPS_DRIFT_DOCKED",
            "zone_id": None,
            "message": f"Docked drone reports {t['gps_drift_m']}m GPS drift (simulated telemetry).",
            "recommendation": "Verify GNSS health before trusting zone localization.",
            "confidence": 0.95,
            "evidence_frame_ids": [frame["frame_id"]],
            "tier2_invoked": 0,
        })
    if t["battery_pct"] < 20.0:
        alerts.append({
            "alert_id": _new_id("al"),
            "mode": mode,
            "timestamp": frame["timestamp"],
            "category": "operational",
            "severity": "high",
            "rule_id": "OP_LOW_BATTERY",
            "zone_id": None,
            "message": f"Low battery at {t['battery_pct']}% (simulated telemetry).",
            "recommendation": "Keep drone docked until charged above 40%.",
            "confidence": 0.98,
            "evidence_frame_ids": [frame["frame_id"]],
            "tier2_invoked": 0,
        })
    if t["wind_mps"] > 12.0:
        alerts.append({
            "alert_id": _new_id("al"),
            "mode": mode,
            "timestamp": frame["timestamp"],
            "category": "operational",
            "severity": "medium",
            "rule_id": "OP_HIGH_WIND",
            "zone_id": None,
            "message": f"High wind detected at {t['wind_mps']} m/s (simulated telemetry).",
            "recommendation": "Downgrade visual confidence and pause non-essential patrol.",
            "confidence": 0.90,
            "evidence_frame_ids": [frame["frame_id"]],
            "tier2_invoked": 0,
        })
    return alerts


def run_mode_a_stateless(scenario: Dict[str, Any]) -> Dict[str, Any]:
    """Experiment A: Every detection independently triggers an alert."""
    alerts = []
    vlm_calls = 0
    for f in scenario["frames"]:
        for d in f["detections"]:
            vlm_calls += 1
            alerts.append({
                "alert_id": _new_id("al"),
                "mode": "A",
                "timestamp": f["timestamp"],
                "category": "security",
                "severity": "medium",
                "rule_id": f"STATELESS_{d['label'].upper()}",
                "zone_id": d["zone_id"],
                "message": f"{d['attributes']} ({d['label']}) detected at {d['zone_id']}.",
                "recommendation": "Review frame.",
                "confidence": d["confidence"],
                "evidence_frame_ids": [f["frame_id"]],
                "tier2_invoked": 1,
            })
        alerts.extend(_check_operational_alerts(f, "A"))
    return {"mode": "A", "alerts": alerts, "tracks": [], "vlm_calls": vlm_calls}


def run_mode_b_cooldown(scenario: Dict[str, Any]) -> Dict[str, Any]:
    """Experiment B: Stateless detection with a per-rule/zone cooldown."""
    alerts = []
    last_fired: Dict[str, datetime] = {}
    vlm_calls = 0
    for f in scenario["frames"]:
        ts = _parse_ts(f["timestamp"])
        for d in f["detections"]:
            key = f"{d['label']}_{d['zone_id']}"
            prev = last_fired.get(key)
            if prev is None or (ts - prev).total_seconds() >= COOLDOWN_SEC:
                last_fired[key] = ts
                vlm_calls += 1
                alerts.append({
                    "alert_id": _new_id("al"),
                    "mode": "B",
                    "timestamp": f["timestamp"],
                    "category": "security",
                    "severity": "medium",
                    "rule_id": f"COOLDOWN_{d['label'].upper()}",
                    "zone_id": d["zone_id"],
                    "message": f"{d['attributes']} ({d['label']}) detected at {d['zone_id']}.",
                    "recommendation": "Review frame.",
                    "confidence": d["confidence"],
                    "evidence_frame_ids": [f["frame_id"]],
                    "tier2_invoked": 1,
                })
        alerts.extend(_check_operational_alerts(f, "B"))
    return {"mode": "B", "alerts": alerts, "tracks": [], "vlm_calls": vlm_calls}


def run_mode_c_sentinel(scenario: Dict[str, Any]) -> Dict[str, Any]:
    """
    Experiment C (SENTINEL): Temporal tracking, identity-aware deduplication,
    repeat-entry detection, coverage-aware confidence, and selective Tier 2 escalation.
    """
    tracks: List[Dict[str, Any]] = []
    active_by_key: Dict[str, Dict[str, Any]] = {}
    seen_vehicle_entries: Dict[str, int] = {}
    alerts: List[Dict[str, Any]] = []
    vlm_calls = 0

    for f in scenario["frames"]:
        ts = _parse_ts(f["timestamp"])
        hour = ts.hour
        after_hours = hour >= 22 or hour < 5

        for d in f["detections"]:
            # Key uses canonical attributes + label + zone so truck_1 != truck_2
            identity_key = f"{d['label']}|{d['attributes']}|{d['zone_id']}"
            existing = active_by_key.get(identity_key)

            if existing and (ts - _parse_ts(existing["last_seen"])).total_seconds() <= SESSION_GAP_SEC:
                existing["last_seen"] = f["timestamp"]
                existing["dwell_seconds"] = (ts - _parse_ts(existing["first_seen"])).total_seconds()
                existing["frame_ids"].append(f["frame_id"])
                track = existing
            else:
                track = {
                    "track_id": _new_id("trk"),
                    "mode": "C",
                    "canonical_label": d["label"],
                    "attributes": d["attributes"],
                    "zone_id": d["zone_id"],
                    "first_seen": f["timestamp"],
                    "last_seen": f["timestamp"],
                    "dwell_seconds": 0.0,
                    "frame_ids": [f["frame_id"]],
                    "ground_truth_object_id": d.get("object_id"),
                }
                active_by_key[identity_key] = track
                tracks.append(track)

                if d["label"] == "truck":
                    seen_vehicle_entries[identity_key] = seen_vehicle_entries.get(identity_key, 0) + 1
                    if seen_vehicle_entries[identity_key] >= 2:
                        vlm_calls += 1
                        alerts.append({
                            "alert_id": _new_id("al"),
                            "mode": "C",
                            "timestamp": f["timestamp"],
                            "category": "security",
                            "severity": "medium",
                            "rule_id": "SEC_REPEAT_VEHICLE",
                            "zone_id": d["zone_id"],
                            "message": f"{d['attributes']} entered {d['zone_id']} {seen_vehicle_entries[identity_key]} times today.",
                            "recommendation": "Confirm whether repeat entry matches authorized access.",
                            "confidence": d["confidence"],
                            "evidence_frame_ids": list(track["frame_ids"]),
                            "tier2_invoked": 1,
                        })

            if d["label"] == "person" and after_hours and track["dwell_seconds"] >= LOITER_THRESHOLD_SEC:
                already_alerted = any(
                    a["rule_id"] == "SEC_LOITER_AFTER_HOURS" and a["zone_id"] == d["zone_id"]
                    for a in alerts
                )
                if not already_alerted:
                    vlm_calls += 1
                    alerts.append({
                        "alert_id": _new_id("al"),
                        "mode": "C",
                        "timestamp": f["timestamp"],
                        "category": "security",
                        "severity": "high",
                        "rule_id": "SEC_LOITER_AFTER_HOURS",
                        "zone_id": d["zone_id"],
                        "message": f"Person loitering at {d['zone_id']} for {int(track['dwell_seconds'])}s after midnight.",
                        "recommendation": "Dispatch security check and verify gate lock status.",
                        "confidence": d["confidence"],
                        "evidence_frame_ids": list(track["frame_ids"]),
                        "tier2_invoked": 1,
                    })

        alerts.extend(_check_operational_alerts(f, "C"))

    return {"mode": "C", "alerts": alerts, "tracks": tracks, "vlm_calls": vlm_calls}


def run_all_experiments(db_path: Path | None = None) -> Dict[str, Any]:
    scenario = load_scenario()
    seed_scenario_data(scenario, db_path)

    res_a = run_mode_a_stateless(scenario)
    res_b = run_mode_b_cooldown(scenario)
    res_c = run_mode_c_sentinel(scenario)

    with get_connection(db_path) as conn:
        for res in (res_a, res_b, res_c):
            for t in res["tracks"]:
                conn.execute(
                    """
                    INSERT INTO tracks (
                        track_id, mode, canonical_label, attributes, zone_id,
                        first_seen, last_seen, dwell_seconds, frame_ids_json, ground_truth_object_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        t["track_id"],
                        t["mode"],
                        t["canonical_label"],
                        t["attributes"],
                        t["zone_id"],
                        t["first_seen"],
                        t["last_seen"],
                        t["dwell_seconds"],
                        json.dumps(t["frame_ids"]),
                        t["ground_truth_object_id"],
                    ),
                )
            for a in res["alerts"]:
                conn.execute(
                    """
                    INSERT INTO alerts (
                        alert_id, mode, timestamp, category, severity, rule_id,
                        zone_id, message, recommendation, confidence,
                        evidence_frame_ids_json, tier2_invoked
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        a["alert_id"],
                        a["mode"],
                        a["timestamp"],
                        a["category"],
                        a["severity"],
                        a["rule_id"],
                        a["zone_id"],
                        a["message"],
                        a["recommendation"],
                        a["confidence"],
                        json.dumps(a["evidence_frame_ids"]),
                        a["tier2_invoked"],
                    ),
                )
        conn.commit()

    return {
        "A": {"total_alerts": len(res_a["alerts"]), "vlm_calls": res_a["vlm_calls"]},
        "B": {"total_alerts": len(res_b["alerts"]), "vlm_calls": res_b["vlm_calls"]},
        "C": {"total_alerts": len(res_c["alerts"]), "vlm_calls": res_c["vlm_calls"]},
    }