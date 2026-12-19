#!/usr/bin/env python3
"""
SENTINEL hardened 24-hour benchmark, v3 (1,440 frames x 20 seeds).

Changes from v2 (each one was a real flaw in the previous benchmark):
  1. Repeat-vehicle scoring: an alert only counts as a hit if it fires at or after
     the SECOND visit (the earliest moment a repeat can be known). Latency is measured
     from the second visit. Alerts on the first visit are counted as false positives
     ("pre-incident"), because a stateless system cannot know it is a repeat.
  2. Generator fix: planted repeat-vehicle incidents now have BOTH visits after hours,
     matching the rule definition. Before, ~15% of planted incidents had a daytime
     second visit that the after-hours filter ignored by design (label/rule mismatch).
  3. Planted vehicles now get distinct observable signatures, so the only deliberate
     identity merge is the two-blue-F150 hard negative.
  4. Coverage metric is COMPUTED, not hardcoded. Mode C derives NOT_OBSERVED records
     from the per-frame field of view; A and B+ have no coverage state. Unobserved
     windows now contain a real (hidden) person, so "silent clear" means something.
  5. New: per-zone observed-time percentage, and alerts per true incident.

Run from backend/:
  python eval_scale.py
"""

from __future__ import annotations

import csv
import json
import random
import statistics
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

TOTAL_FRAMES = 1440  # 24 hours at 1 frame/minute
NUM_SEEDS = 20
ZONES = ("main_gate", "garage", "rear_perimeter")
COOLDOWN_SWEEP = (5, 10, 15, 20, 30, 45, 60)

DETECTION_DROPOUT_RATE = 0.10
LOITER_DWELL_MIN = 3
REPEAT_VEHICLE_WINDOW_MIN = 180
REPEAT_VEHICLE_MIN_VISITS = 2

SEDAN_SIGS = [f"{c}_sedan_{m}" for c in ("silver", "black", "red") for m in ("Camry", "Civic", "RAV4")]


def is_after_hours(t: int) -> bool:
    """After hours: 00:00-06:00 (0..359) and 21:00-23:59 (1260..1439)."""
    return t < 360 or t >= 1260


def generate_day(seed: int) -> Tuple[List[dict], List[dict], List[dict]]:
    """
    Returns:
      frames: 1,440 minute dicts
      observable_gt: 6 planted incidents inside the field of view
      unobserved_gt: 2 planted real events hidden in NOT_OBSERVED windows
    """
    rng = random.Random(seed)
    zone_in_fov: Dict[int, set] = {}
    events_by_min: Dict[int, List[dict]] = {}
    observable_gt: List[dict] = []
    unobserved_gt: List[dict] = []

    def add_event(t: int, ev: dict) -> None:
        if 0 <= t < TOTAL_FRAMES:
            events_by_min.setdefault(t, []).append(ev)

    # 1) Patrol FOV schedule
    for t in range(TOTAL_FRAMES):
        phase = (t // 5) % 3
        if phase == 0:
            zone_in_fov[t] = {"main_gate"}
        elif phase == 1:
            zone_in_fov[t] = {"main_gate", "garage"}
        else:
            zone_in_fov[t] = {"garage", "rear_perimeter"}

    inc_counter = 0

    # 2) 3 observable after-hours loitering incidents (4-8 min)
    loiter_starts = sorted(rng.sample([20, 85, 150, 220, 290, 1280, 1340], 3))
    for start in loiter_starts:
        inc_counter += 1
        zone = rng.choice(["main_gate", "rear_perimeter"])
        dwell = rng.randint(4, 8)
        inc_id = f"SEC_LOITER_{inc_counter}"
        observable_gt.append({
            "id": inc_id, "type": "loiter", "zone": zone,
            "start": start, "end": start + dwell - 1,
            "t_ref": start,  # latency measured from when the behaviour begins
        })
        for t in range(start, min(start + dwell, TOTAL_FRAMES)):
            zone_in_fov[t].add(zone)
            if rng.random() >= DETECTION_DROPOUT_RATE:
                add_event(t, {
                    "kind": "person", "zone": zone, "after_hours": is_after_hours(t),
                    "obs_sig": f"person_{zone}",
                    "true_entity": f"true_person_{inc_id}",
                    "incident_id": inc_id, "is_hard_negative": False,
                })

    # 3) 3 observable repeat-vehicle incidents, BOTH visits after hours (matches the rule)
    veh_starts = sorted(rng.sample([30, 110, 200, 1270, 1290, 1310], 3))
    veh_sigs = rng.sample(SEDAN_SIGS, 3)  # distinct signatures: no accidental merges
    for first_t, obs_sig in zip(veh_starts, veh_sigs):
        inc_counter += 1
        gap = rng.randint(45, 140)
        second_t = min(first_t + gap, TOTAL_FRAMES - 10)
        assert is_after_hours(first_t) and is_after_hours(second_t + 1)
        inc_id = f"SEC_REPEAT_VEHICLE_{inc_counter}"
        observable_gt.append({
            "id": inc_id, "type": "repeat_vehicle", "zone": "garage",
            "start": first_t, "end": second_t,
            "t_ref": second_t,  # a repeat cannot be known before the second visit
        })
        for t in (first_t, first_t + 1, second_t, second_t + 1):
            zone_in_fov[t].add("garage")
            if rng.random() >= DETECTION_DROPOUT_RATE:
                add_event(t, {
                    "kind": "vehicle", "zone": "garage", "after_hours": is_after_hours(t),
                    "obs_sig": obs_sig,
                    "true_entity": f"true_veh_{inc_id}",
                    "incident_id": inc_id, "is_hard_negative": False,
                })

    # 4) HARD NEGATIVES
    #    (a) daytime staff lingering 5-8 min at main_gate
    for i in range(2):
        start = rng.randint(480, 1080)
        dwell = rng.randint(5, 8)
        for t in range(start, min(start + dwell, TOTAL_FRAMES)):
            zone_in_fov[t].add("main_gate")
            if rng.random() >= DETECTION_DROPOUT_RATE:
                add_event(t, {
                    "kind": "person", "zone": "main_gate", "after_hours": False,
                    "obs_sig": "person_main_gate", "true_entity": f"staff_{i}",
                    "incident_id": None, "is_hard_negative": True,
                })

    #    (b) two DISTINCT blue Ford F150s, one visit each, identical observable signature
    f150_t1 = rng.randint(40, 200)
    f150_t2 = f150_t1 + rng.randint(35, 110)
    for idx, vt in enumerate((f150_t1, f150_t2)):
        for t in (vt, vt + 1):
            zone_in_fov[t].add("garage")
            add_event(t, {
                "kind": "vehicle", "zone": "garage", "after_hours": is_after_hours(t),
                "obs_sig": "blue_ford_f150",
                "true_entity": f"distinct_blue_f150_{idx}",
                "incident_id": None, "is_hard_negative": True,
            })

    # 5) Benign noise
    for _ in range(rng.randint(15, 25)):
        t = rng.randint(0, TOTAL_FRAMES - 3)
        zone = rng.choice(ZONES)
        dur = rng.randint(1, 2)
        for dt in range(dur):
            if zone in zone_in_fov[t + dt] and rng.random() >= DETECTION_DROPOUT_RATE:
                add_event(t + dt, {
                    "kind": "person", "zone": zone, "after_hours": is_after_hours(t + dt),
                    "obs_sig": f"person_{zone}", "true_entity": f"passerby_{t}_{dt}",
                    "incident_id": None, "is_hard_negative": False,
                })

    for i in range(rng.randint(6, 10)):
        t = rng.randint(420, 1140)
        if "garage" in zone_in_fov[t]:
            add_event(t, {
                "kind": "vehicle", "zone": "garage", "after_hours": False,
                "obs_sig": f"delivery_van_{i}", "true_entity": f"delivery_{i}",
                "incident_id": None, "is_hard_negative": False,
            })

    # 6) 2 UNOBSERVED windows: a real person is present for 5 minutes but the zone is out of
    #    view. No detection can exist, so no mode can alert. Only a mode that tracks coverage
    #    can tell the operator it could not see.
    unobs_starts = sorted(rng.sample([100, 260, 1300], 2))
    for i, start in enumerate(unobs_starts, start=1):
        zone = "rear_perimeter" if i == 1 else "garage"
        unobserved_gt.append({
            "id": f"UNOBS_{i}", "zone": zone, "start": start, "end": start + 4,
            "hidden_event": "person present, not visible to camera",
        })
        for t in range(start, min(start + 5, TOTAL_FRAMES)):
            zone_in_fov[t].discard(zone)
            # nothing can be detected in a zone that is out of view
            if t in events_by_min:
                events_by_min[t] = [e for e in events_by_min[t] if e["zone"] != zone]

    # 7) Operational / data-integrity events (reported separately from security)
    op_minutes = {
        rng.randint(100, 400): "OP_LOW_BATTERY",
        rng.randint(500, 900): "OP_HIGH_WIND",
        rng.randint(1000, 1300): "DATA_GPS_DRIFT_DOCKED",
    }

    frames = [
        {
            "t": t,
            "in_fov": set(zone_in_fov[t]),
            "events": events_by_min.get(t, []),
            "op_alert": op_minutes.get(t),
        }
        for t in range(TOTAL_FRAMES)
    ]
    return frames, observable_gt, unobserved_gt


def coverage_pct(frames: List[dict]) -> Dict[str, float]:
    return {z: round(100.0 * sum(1 for f in frames if z in f["in_fov"]) / len(frames), 1) for z in ZONES}


def score_run(
    sec_alerts: List[dict],
    observable_gt: List[dict],
    unobserved_gt: List[dict],
    coverage_log: Optional[Set[Tuple[int, str]]],
    op_alerts: int,
    merge_errors: int,
    vlm_calls: int,
) -> dict:
    gt_map = {inc["id"]: inc for inc in observable_gt}
    first_hit: Dict[str, int] = {}
    duplicates = 0
    fp = 0
    fp_pre_incident = 0

    for a in sec_alerts:
        inc_id = a.get("incident_id")
        if inc_id in gt_map:
            if a["t"] < gt_map[inc_id]["t_ref"]:
                # fired before the incident could be known (e.g. first visit of a repeat vehicle)
                fp += 1
                fp_pre_incident += 1
            elif inc_id not in first_hit:
                first_hit[inc_id] = a["t"]
            else:
                duplicates += 1
        else:
            fp += 1

    tp = len(first_hit)
    fn = len(gt_map) - tp
    recall = tp / len(gt_map) if gt_map else 1.0
    total_alerts = len(sec_alerts)
    precision = tp / total_alerts if total_alerts else 0.0  # incidents caught / alerts raised
    alerts_per_tp = total_alerts / tp if tp else float(total_alerts)

    def type_stats(kind: str) -> Tuple[float, float]:
        ids = [i for i, inc in gt_map.items() if inc["type"] == kind]
        hits = [i for i in ids if i in first_hit]
        rec = len(hits) / len(ids) if ids else 1.0
        lat = statistics.mean([first_hit[i] - gt_map[i]["t_ref"] for i in hits]) if hits else 0.0
        return rec, lat

    loiter_recall, loiter_lat = type_stats("loiter")
    veh_recall, veh_lat = type_stats("repeat_vehicle")

    latencies = [first_hit[i] - gt_map[i]["t_ref"] for i in first_hit]
    mean_latency = statistics.mean(latencies) if latencies else 0.0

    # Coverage: computed from the mode's own coverage log (None = mode has no coverage state)
    unobs_flagged = 0
    if coverage_log is not None:
        for w in unobserved_gt:
            if all((t, w["zone"]) in coverage_log for t in range(w["start"], w["end"] + 1)):
                unobs_flagged += 1
    silent_clear = len(unobserved_gt) - unobs_flagged

    return {
        "security_alerts": total_alerts,
        "op_data_alerts": op_alerts,
        "tp": tp, "fp": fp, "fn": fn,
        "fp_pre_incident": fp_pre_incident,
        "duplicates": duplicates,
        "merge_errors": merge_errors,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "alerts_per_tp": round(alerts_per_tp, 2),
        "latency_min": round(mean_latency, 2),
        "unobs_flagged": unobs_flagged,
        "silent_clear": silent_clear,
        "vlm_calls": vlm_calls,
        "loiter_recall": round(loiter_recall, 4),
        "loiter_latency_min": round(loiter_lat, 2),
        "veh_recall": round(veh_recall, 4),
        "veh_latency_min": round(veh_lat, 2),
        "alerts": sec_alerts,  # kept for diagnostics, dropped from summaries
    }


def run_mode_a(frames, obs_gt, unobs_gt) -> dict:
    sec_alerts, op_alerts, vlm_calls = [], 0, 0
    for f in frames:
        if f["op_alert"]:
            op_alerts += 1
        for ev in f["events"]:
            vlm_calls += 1
            sec_alerts.append({"t": f["t"], "incident_id": ev["incident_id"]})
    return score_run(sec_alerts, obs_gt, unobs_gt, None, op_alerts, 0, vlm_calls)


def run_mode_b_plus(frames, obs_gt, unobs_gt, cooldown_min: int) -> dict:
    """Fairer baseline: cooldown per (zone, kind) + after-hours filter."""
    sec_alerts, op_alerts, vlm_calls = [], 0, 0
    last_alert: Dict[Tuple[str, str], int] = {}
    for f in frames:
        if f["op_alert"]:
            op_alerts += 1
        for ev in f["events"]:
            if not ev["after_hours"]:
                continue
            key = (ev["zone"], ev["kind"])
            if key not in last_alert or (f["t"] - last_alert[key]) >= cooldown_min:
                last_alert[key] = f["t"]
                vlm_calls += 1
                sec_alerts.append({"t": f["t"], "incident_id": ev["incident_id"]})
    return score_run(sec_alerts, obs_gt, unobs_gt, None, op_alerts, 0, vlm_calls)


def run_mode_c(frames, obs_gt, unobs_gt, grace_min: int = 1) -> dict:
    """
    SENTINEL (no oracle entity ids):
      - Loitering: after-hours + dwell >= 3 min, tolerating grace_min missed frames
      - Repeat vehicle: attribute-signature matching inside a 180-min window
      - Coverage: records NOT_OBSERVED for every (minute, zone) outside the camera footprint
    """
    sec_alerts, op_alerts, merge_errors, vlm_calls = [], 0, 0, 0
    person_state: Dict[str, dict] = {}
    vehicle_visits: Dict[str, List[Tuple[int, str, Optional[str]]]] = {}
    vehicle_alerted: set = set()
    coverage_log: Set[Tuple[int, str]] = set()

    for f in frames:
        t = f["t"]
        if f["op_alert"]:
            op_alerts += 1

        for z in ZONES:
            if z not in f["in_fov"]:
                coverage_log.add((t, z))  # NOT_OBSERVED

        seen_person_sigs = set()
        for ev in f["events"]:
            if ev["kind"] == "person":
                if not ev["after_hours"]:
                    continue
                sig = ev["obs_sig"]
                seen_person_sigs.add(sig)
                st = person_state.get(sig)
                if st is None:
                    person_state[sig] = {"streak": 1, "missed": 0, "alerted": False}
                else:
                    st["streak"] += 1
                    st["missed"] = 0
                st = person_state[sig]
                if st["streak"] >= LOITER_DWELL_MIN and not st["alerted"]:
                    st["alerted"] = True
                    vlm_calls += 1
                    sec_alerts.append({"t": t, "incident_id": ev["incident_id"]})

            elif ev["kind"] == "vehicle":
                if not ev["after_hours"]:
                    continue
                sig = ev["obs_sig"]
                visits = vehicle_visits.setdefault(sig, [])
                if not visits or (t - visits[-1][0]) > 5:
                    visits.append((t, ev["true_entity"], ev["incident_id"]))
                recent = [v for v in visits if (t - v[0]) <= REPEAT_VEHICLE_WINDOW_MIN]
                if len(recent) >= REPEAT_VEHICLE_MIN_VISITS and sig not in vehicle_alerted:
                    vehicle_alerted.add(sig)
                    vlm_calls += 1
                    if len({v[1] for v in recent}) > 1:
                        merge_errors += 1  # two distinct true vehicles merged into one track
                    sec_alerts.append({"t": t, "incident_id": ev["incident_id"]})

        for sig in list(person_state.keys()):
            if sig not in seen_person_sigs:
                person_state[sig]["missed"] += 1
                if person_state[sig]["missed"] > grace_min:
                    del person_state[sig]

    return score_run(sec_alerts, obs_gt, unobs_gt, coverage_log, op_alerts, merge_errors, vlm_calls)


SUMMARY_KEYS = (
    "security_alerts", "op_data_alerts", "tp", "fp", "fn", "fp_pre_incident",
    "duplicates", "merge_errors", "precision", "recall", "alerts_per_tp",
    "latency_min", "unobs_flagged", "silent_clear", "vlm_calls",
    "loiter_recall", "loiter_latency_min", "veh_recall", "veh_latency_min",
)


def summarize(rows: List[dict]) -> dict:
    out = {}
    for k in SUMMARY_KEYS:
        vals = [r[k] for r in rows]
        out[k] = {
            "mean": round(statistics.mean(vals), 2),
            "min": round(min(vals), 2),
            "max": round(max(vals), 2),
        }
    return out


def main() -> None:
    rows_a: List[dict] = []
    rows_bplus: Dict[int, List[dict]] = {cd: [] for cd in COOLDOWN_SWEEP}
    rows_c: Dict[int, List[dict]] = {g: [] for g in (0, 1, 2)}
    cov_rows: List[Dict[str, float]] = []

    for seed in range(NUM_SEEDS):
        frames, obs_gt, unobs_gt = generate_day(seed)
        cov_rows.append(coverage_pct(frames))
        rows_a.append(run_mode_a(frames, obs_gt, unobs_gt))
        for cd in COOLDOWN_SWEEP:
            rows_bplus[cd].append(run_mode_b_plus(frames, obs_gt, unobs_gt, cd))
        for g in (0, 1, 2):
            rows_c[g].append(run_mode_c(frames, obs_gt, unobs_gt, grace_min=g))

    sum_a = summarize(rows_a)
    sum_bplus = {cd: summarize(rows_bplus[cd]) for cd in COOLDOWN_SWEEP}
    sum_c = {g: summarize(rows_c[g]) for g in (0, 1, 2)}
    zone_cov = {z: round(statistics.mean(r[z] for r in cov_rows), 1) for z in ZONES}

    # B+ "best" cooldown: highest recall, then fewest security alerts
    best_cd = max(COOLDOWN_SWEEP, key=lambda cd: (sum_bplus[cd]["recall"]["mean"], -sum_bplus[cd]["security_alerts"]["mean"]))
    best_b = sum_bplus[best_cd]
    best_c = sum_c[1]

    fleet_projection = []
    for docks in (1, 20, 200):
        fleet_projection.append({
            "docks": docks,
            "mode_a_sec_alerts": round(sum_a["security_alerts"]["mean"] * docks, 1),
            f"mode_bplus_{best_cd}m_sec_alerts": round(best_b["security_alerts"]["mean"] * docks, 1),
            "mode_c_g1_sec_alerts": round(best_c["security_alerts"]["mean"] * docks, 1),
            "mode_a_vlm_calls": round(sum_a["vlm_calls"]["mean"] * docks, 1),
            "mode_c_g1_vlm_calls": round(best_c["vlm_calls"]["mean"] * docks, 1),
        })

    out_dir = Path(__file__).parent
    json_path = out_dir / "eval_scale_results.json"
    csv_path = out_dir / "eval_scale_summary.csv"
    chart_path = out_dir / "recall_vs_alerts.png"

    payload = {
        "config": {
            "total_frames_per_seed": TOTAL_FRAMES,
            "num_seeds": NUM_SEEDS,
            "detection_dropout_rate": DETECTION_DROPOUT_RATE,
            "cooldown_sweep_minutes": list(COOLDOWN_SWEEP),
            "best_bplus_cooldown_min": best_cd,
            "scoring_note": "Repeat-vehicle hits require alert time >= second visit; earlier alerts count as false positives. Latency measured from second visit.",
        },
        "zone_observed_pct_mean": zone_cov,
        "summary": {"mode_a": sum_a, "mode_b_plus": sum_bplus, "mode_c_by_grace": sum_c},
        "fleet_projection": fleet_projection,
    }
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    entries = [
        ("Mode A (Stateless)", sum_a),
        *[(f"Mode B+ (cd={cd}m)", sum_bplus[cd]) for cd in COOLDOWN_SWEEP],
        *[(f"Mode C (grace={g}m)", sum_c[g]) for g in (0, 1, 2)],
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["mode", "sec_alerts_mean", "sec_alerts_range", "fp_mean", "fp_pre_incident_mean", "dups_mean",
                    "merge_err_mean", "precision", "recall", "alerts_per_tp", "latency_min",
                    "loiter_recall", "loiter_latency_min", "veh_recall", "veh_latency_min",
                    "unobs_flagged", "silent_clear", "vlm_calls"])
        for label, s in entries:
            w.writerow([
                label, s["security_alerts"]["mean"],
                f"{s['security_alerts']['min']}-{s['security_alerts']['max']}",
                s["fp"]["mean"], s["fp_pre_incident"]["mean"], s["duplicates"]["mean"],
                s["merge_errors"]["mean"], s["precision"]["mean"], s["recall"]["mean"],
                s["alerts_per_tp"]["mean"], s["latency_min"]["mean"],
                s["loiter_recall"]["mean"], s["loiter_latency_min"]["mean"],
                s["veh_recall"]["mean"], s["veh_latency_min"]["mean"],
                s["unobs_flagged"]["mean"], s["silent_clear"]["mean"], s["vlm_calls"]["mean"],
            ])

    print(f"=== SENTINEL Hardened Benchmark v3 ({TOTAL_FRAMES} frames x {NUM_SEEDS} seeds, {int(DETECTION_DROPOUT_RATE*100)}% dropout) ===")
    print(f"{'Mode':<20} {'SecAlerts':<16} {'FP':<6} {'PreInc':<7} {'Dups':<6} {'Merge':<6} {'Prec':<6} {'Rec':<6} {'Al/TP':<6} {'Lat(m)':<7} {'UnobsFlag':<10} {'SilentClr':<9}")
    print("-" * 114)
    for label, s in entries:
        rng_s = f"{s['security_alerts']['mean']} [{s['security_alerts']['min']}-{s['security_alerts']['max']}]"
        print(
            f"{label:<20} {rng_s:<16} {s['fp']['mean']:<6} {s['fp_pre_incident']['mean']:<7} {s['duplicates']['mean']:<6} "
            f"{s['merge_errors']['mean']:<6} {s['precision']['mean']:<6} {s['recall']['mean']:<6} "
            f"{s['alerts_per_tp']['mean']:<6} {s['latency_min']['mean']:<7} {s['unobs_flagged']['mean']:<10} {s['silent_clear']['mean']:<9}"
        )

    print("\n=== Per-Type Breakdown (latency: loiter from start, vehicle from 2nd visit) ===")
    print(f"{'Mode':<20} {'Loiter Rec':<12} {'Loiter Lat(m)':<15} {'Veh Rec':<10} {'Veh Lat(m)':<12}")
    print("-" * 70)
    for label, s in entries:
        print(
            f"{label:<20} {s['loiter_recall']['mean']:<12} {s['loiter_latency_min']['mean']:<15} "
            f"{s['veh_recall']['mean']:<10} {s['veh_latency_min']['mean']:<12}"
        )

    print("\n=== Share of the day each zone was actually observed (mean over seeds) ===")
    for z, p in zone_cov.items():
        print(f"  {z:<16} observed {p}% of the day, NOT_OBSERVED {round(100 - p, 1)}%")

    print(f"\n=== Fleet Projection (Linear, using B+ best cd={best_cd}m vs C grace=1m) ===")
    for row in fleet_projection:
        print(
            f"{row['docks']:>3} dock(s): A={row['mode_a_sec_alerts']} | "
            f"B+({best_cd}m)={row[f'mode_bplus_{best_cd}m_sec_alerts']} | "
            f"C(g=1)={row['mode_c_g1_sec_alerts']} security alerts/night"
        )

    print(f"\nSaved:\n  - {json_path}\n  - {csv_path}")

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        xs_b = [sum_bplus[cd]["security_alerts"]["mean"] for cd in COOLDOWN_SWEEP]
        ys_b = [sum_bplus[cd]["recall"]["mean"] for cd in COOLDOWN_SWEEP]

        plt.figure(figsize=(7.5, 4.8))
        plt.plot(xs_b, ys_b, marker="o", linewidth=2, label="Mode B+ (cooldown + after-hours)")
        for cd, x, y in zip(COOLDOWN_SWEEP, xs_b, ys_b):
            plt.annotate(f"{cd}m", (x, y), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=8)

        colors = {0: "#f59e0b", 1: "#0ea5e9", 2: "#10b981"}
        for g in (0, 1, 2):
            plt.scatter(
                [sum_c[g]["security_alerts"]["mean"]], [sum_c[g]["recall"]["mean"]],
                s=110, zorder=5, color=colors[g],
                label=f"Mode C (grace={g}m): {sum_c[g]['security_alerts']['mean']} alerts, R={sum_c[g]['recall']['mean']}",
            )
        plt.xlabel("Mean security alerts per 24h (20 seeds)")
        plt.ylabel("Mean incident recall")
        plt.title("Recall vs. security alerts: Mode B+ curve vs. SENTINEL (10% dropout)")
        plt.grid(alpha=0.3)
        plt.legend()
        plt.tight_layout()
        plt.savefig(chart_path, dpi=150)
        print(f"  - {chart_path}")
    except ImportError:
        print("  (Skipped recall_vs_alerts.png: install matplotlib to generate the chart.)")


if __name__ == "__main__":
    main()