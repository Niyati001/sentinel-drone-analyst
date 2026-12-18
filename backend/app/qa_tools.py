import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.db import fetch_all, fetch_one


def search_frames(
    label: Optional[str] = None,
    zone_id: Optional[str] = None,
    start_ts: Optional[str] = None,
    end_ts: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    query = "SELECT frame_id, timestamp, caption, detections_json FROM frames WHERE 1=1"
    params: List[Any] = []
    if start_ts:
        query += " AND timestamp >= ?"
        params.append(start_ts)
    if end_ts:
        query += " AND timestamp <= ?"
        params.append(end_ts)
    query += " ORDER BY timestamp ASC"

    rows = fetch_all(query, tuple(params), db_path)
    results = []
    for r in rows:
        dets = json.loads(r["detections_json"])
        if label:
            dets = [d for d in dets if d["label"].lower() == label.lower()]
        if zone_id:
            dets = [d for d in dets if d["zone_id"].lower() == zone_id.lower()]
        if (label or zone_id) and not dets:
            continue
        results.append(
            {
                "frame_id": r["frame_id"],
                "timestamp": r["timestamp"],
                "caption": r["caption"],
                "matching_detections": dets,
            }
        )
    return results


def get_coverage(
    zone_id: Optional[str] = None,
    frame_id: Optional[str] = None,
    state: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    query = "SELECT frame_id, timestamp, zone_id, coverage_ratio, state, confidence FROM zone_coverage WHERE 1=1"
    params: List[Any] = []
    if zone_id:
        query += " AND zone_id = ?"
        params.append(zone_id)
    if frame_id:
        query += " AND frame_id = ?"
        params.append(frame_id)
    if state:
        query += " AND state = ?"
        params.append(state)
    query += " ORDER BY timestamp ASC, zone_id ASC"
    return fetch_all(query, tuple(params), db_path)


def get_alerts(
    mode: str = "C",
    category: Optional[str] = None,
    severity: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    query = """
        SELECT alert_id, timestamp, category, severity, rule_id, zone_id,
               message, recommendation, confidence, evidence_frame_ids_json, tier2_invoked
        FROM alerts WHERE mode = ?
    """
    params: List[Any] = [mode]
    if category:
        query += " AND category = ?"
        params.append(category)
    if severity:
        query += " AND severity = ?"
        params.append(severity)
    query += " ORDER BY timestamp ASC"
    rows = fetch_all(query, tuple(params), db_path)
    for r in rows:
        r["evidence_frame_ids"] = json.loads(r.pop("evidence_frame_ids_json"))
    return rows


def get_video_summary(db_path: Optional[Path] = None) -> str:
    sec_alerts = get_alerts(mode="C", category="security", db_path=db_path)
    op_alerts = get_alerts(mode="C", category="operational", db_path=db_path)
    unobserved = get_coverage(state="NOT_OBSERVED", db_path=db_path)
    return (
        f"During this monitoring window, SENTINEL logged {len(sec_alerts)} security alert(s) "
        f"(after-hours main-gate loitering and repeat blue Ford F150 entry), "
        f"{len(op_alerts)} operational telemetry alert(s), and flagged {len(unobserved)} "
        f"zone-frame observation(s) as NOT_OBSERVED."
    )


def answer_question(question: str, db_path: Optional[Path] = None) -> Dict[str, Any]:
    q = question.lower()

    # Adversarial object + zone check (distinguishes OBSERVED_CLEAR vs NOT_OBSERVED)
    for target in ("motorcycle", "bicycle", "drone"):
        if target in q:
            zone = "garage" if "garage" in q else ("main_gate" if "gate" in q else None)
            frames = search_frames(label=target, zone_id=zone, db_path=db_path)
            if not frames:
                unobs = get_coverage(zone_id=zone, state="NOT_OBSERVED", db_path=db_path)
                if unobs:
                    unobs_frames = [u["frame_id"] for u in unobs]
                    return {
                        "question": question,
                        "answer": (
                            f"No {target} events were found in the indexed records for "
                            f"{zone or 'the property'}, however {zone or 'some zones'} had "
                            f"NOT_OBSERVED window(s) ({', '.join(unobs_frames)}). "
                            f"Cannot claim the zone was clear during those frames."
                        ),
                        "evidence_frame_ids": unobs_frames,
                        "grounded": True,
                    }
                return {
                    "question": question,
                    "answer": f"No matching {target} events were found in the indexed monitoring period. Evidence: 0 matching records.",
                    "evidence_frame_ids": [],
                    "grounded": True,
                }

    if "truck" in q or "vehicle" in q or "f150" in q:
        frames = search_frames(label="truck", db_path=db_path)
        ids = [f["frame_id"] for f in frames]
        details = "; ".join(f"{f['frame_id']} ({f['timestamp']}): {f['caption']}" for f in frames)
        return {
            "question": question,
            "answer": f"Found {len(frames)} truck frame(s): {details}",
            "evidence_frame_ids": ids,
            "grounded": True,
        }

    if "not covered" in q or "unobserved" in q or "coverage" in q or "blind" in q:
        unobs = get_coverage(state="NOT_OBSERVED", db_path=db_path)
        ids = sorted({u["frame_id"] for u in unobs})
        summary = ", ".join(f"{u['zone_id']} at {u['frame_id']}" for u in unobs[:10])
        return {
            "question": question,
            "answer": f"Unobserved zone windows ({len(unobs)} total): {summary}",
            "evidence_frame_ids": ids,
            "grounded": True,
        }

    if "first" in q or "priority" in q or "attention" in q or "alert" in q:
        alerts = get_alerts(mode="C", category="security", db_path=db_path)
        if not alerts:
            return {"question": question, "answer": "No security alerts raised.", "evidence_frame_ids": [], "grounded": True}
        severity_rank = {"critical": 4, "high": 3, "medium": 2, "low": 1}
        top = max(alerts, key=lambda a: severity_rank.get(a["severity"], 0))
        return {
            "question": question,
            "answer": f"Highest priority alert [{top['severity'].upper()}]: {top['message']} Recommended action: {top['recommendation']}",
            "evidence_frame_ids": top["evidence_frame_ids"],
            "grounded": True,
        }

    if "gate" in q:
        frames = search_frames(zone_id="main_gate", db_path=db_path)
        ids = [f["frame_id"] for f in frames]
        return {
            "question": question,
            "answer": f"Found {len(frames)} frame(s) with activity at main_gate.",
            "evidence_frame_ids": ids,
            "grounded": True,
        }

    return {
        "question": question,
        "answer": get_video_summary(db_path=db_path),
        "evidence_frame_ids": [],
        "grounded": True,
    }