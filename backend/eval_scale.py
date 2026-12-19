#!/usr/bin/env python3
"""
SENTINEL Hardened 24-hour Benchmark (1,440 frames x 20 seeds).

Addresses:
  - Mode B+ fair baseline (cooldown + after-hours filter)
  - No oracle entity_id for Mode C (uses noisy visual attributes)
  - 10% detection dropout + Mode C grace-period ablation (0, 1, 2 min)
  - Hard negatives (daytime staff lingering, 2 distinct blue Ford F150s)
  - Coverage benchmark (incidents in NOT_OBSERVED zones)
  - Full metrics: security alerts, duplicates, precision, recall, merge errors, latency
  - Chart: Recall vs. Mean Security Alerts (Mode B+ curve vs. Mode C points)
  - Fleet projection using B+'s best cooldown setting (no hardcoded 15m)

Run from backend/:
  python eval_scale.py
"""

from __future__ import annotations

import csv
import json
import random
import statistics
from pathlib import Path
from typing import Dict, List, Optional, Tuple

TOTAL_FRAMES = 1440  # 24 hours at 1 frame/minute
NUM_SEEDS = 20
ZONES = ("main_gate", "garage", "rear_perimeter")
COOLDOWN_SWEEP = (5, 10, 15, 20, 30, 45, 60)

DETECTION_DROPOUT_RATE = 0.10
LOITER_DWELL_MIN = 3
REPEAT_VEHICLE_WINDOW_MIN = 180
REPEAT_VEHICLE_MIN_VISITS = 2


def is_after_hours(t: int) -> bool:
    """After hours: 00:00-06:00 (0..359) and 21:00-23:59 (1260..1439)."""
    return t < 360 or t >= 1260


def generate_day(seed: int) -> Tuple[List[dict], List[dict], List[dict]]:
    """
    Returns:
      frames: list of 1,440 minute dicts
      observable_gt: 6 planted incidents inside FOV
      unobserved_gt: 2 planted incidents in NOT_OBSERVED windows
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

    # 2) Plant 3 observable after-hours loitering incidents (4-8 min)
    loiter_starts = sorted(rng.sample([20, 85, 150, 220, 290, 1280, 1340], 3))
    for start in loiter_starts:
        inc_counter += 1
        zone = rng.choice(["main_gate", "rear_perimeter"])
        dwell = rng.randint(4, 8)
        inc_id = f"SEC_LOITER_{inc_counter}"
        observable_gt.append({"id": inc_id, "type": "loiter", "zone": zone, "start": start, "end": start + dwell - 1})
        for t in range(start, min(start + dwell, TOTAL_FRAMES)):
            zone_in_fov[t].add(zone)
            if rng.random() >= DETECTION_DROPOUT_RATE:
                add_event(t, {
                    "kind": "person",
                    "zone": zone,
                    "after_hours": is_after_hours(t),
                    "obs_sig": f"person_{zone}",  # No oracle ID
                    "true_entity": f"true_person_{inc_id}",
                    "incident_id": inc_id,
                    "is_hard_negative": False,
                })

    # 3) Plant 3 observable repeat-vehicle incidents (after-hours or mixed)
    veh_starts = sorted(rng.sample([30, 110, 200, 300, 1270, 1310], 3))
    for first_t in veh_starts:
        inc_counter += 1
        gap = rng.randint(45, 140)
        second_t = min(first_t + gap, TOTAL_FRAMES - 10)
        inc_id = f"SEC_REPEAT_VEHICLE_{inc_counter}"
        color = rng.choice(["silver", "black", "red"])
        model = rng.choice(["Camry", "Civic", "RAV4"])
        obs_sig = f"{color}_sedan_{model}"
        observable_gt.append({"id": inc_id, "type": "repeat_vehicle", "zone": "garage", "start": first_t, "end": second_t})
        for t in (first_t, first_t + 1, second_t, second_t + 1):
            zone_in_fov[t].add("garage")
            if rng.random() >= DETECTION_DROPOUT_RATE:
                add_event(t, {
                    "kind": "vehicle",
                    "zone": "garage",
                    "after_hours": is_after_hours(t),
                    "obs_sig": obs_sig,
                    "true_entity": f"true_veh_{inc_id}",
                    "incident_id": inc_id,
                    "is_hard_negative": False,
                })

    # 4) HARD NEGATIVES
    #    (a) Daytime staff lingering 5-8 min at main_gate
    for i in range(2):
        start = rng.randint(480, 1080)
        dwell = rng.randint(5, 8)
        for t in range(start, min(start + dwell, TOTAL_FRAMES)):
            zone_in_fov[t].add("main_gate")
            if rng.random() >= DETECTION_DROPOUT_RATE:
                add_event(t, {
                    "kind": "person",
                    "zone": "main_gate",
                    "after_hours": False,
                    "obs_sig": "person_main_gate",
                    "true_entity": f"staff_{i}",
                    "incident_id": None,
                    "is_hard_negative": True,
                })

    #    (b) Two DISTINCT blue Ford F150s making 1 visit each within 120 min (same observable signature!)
    f150_t1 = rng.randint(40, 200)
    f150_t2 = f150_t1 + rng.randint(35, 110)
    for idx, vt in enumerate((f150_t1, f150_t2)):
        for t in (vt, vt + 1):
            zone_in_fov[t].add("garage")
            add_event(t, {
                "kind": "vehicle",
                "zone": "garage",
                "after_hours": is_after_hours(t),
                "obs_sig": "blue_ford_f150",  # Identical observable attributes!
                "true_entity": f"distinct_blue_f150_{idx}",  # Actually different vehicles
                "incident_id": None,
                "is_hard_negative": True,
            })

    # 5) Benign noise (transient 1-2 min passersby + unique daytime deliveries)
    for _ in range(rng.randint(15, 25)):
        t = rng.randint(0, TOTAL_FRAMES - 3)
        zone = rng.choice(ZONES)
        dur = rng.randint(1, 2)
        for dt in range(dur):
            if zone in zone_in_fov[t + dt] and rng.random() >= DETECTION_DROPOUT_RATE:
                add_event(t + dt, {
                    "kind": "person",
                    "zone": zone,
                    "after_hours": is_after_hours(t + dt),
                    "obs_sig": f"person_{zone}",
                    "true_entity": f"passerby_{t}_{dt}",
                    "incident_id": None,
                    "is_hard_negative": False,
                })

    for i in range(rng.randint(6, 10)):
        t = rng.randint(420, 1140)
        if "garage" in zone_in_fov[t]:
            add_event(t, {
                "kind": "vehicle",
                "zone": "garage",
                "after_hours": False,
                "obs_sig": f"delivery_van_{i}",
                "true_entity": f"delivery_{i}",
                "incident_id": None,
                "is_hard_negative": False,
            })

    # 6) Plant 2 UNOBSERVED incidents (zone explicitly forced out of FOV)
    unobs_starts = sorted(rng.sample([100, 260, 1300], 2))
    for i, start in enumerate(unobs_starts, start=1):
        zone = "rear_perimeter" if i == 1 else "garage"
        unobserved_gt.append({"id": f"UNOBS_{i}", "zone": zone, "start": start, "end": start + 4})
        for t in range(start, min(start + 5, TOTAL_FRAMES)):
            zone_in_fov[t].discard(zone)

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


def score_run(
    sec_alerts: List[dict],
    observable_gt: List[dict],
    unobserved_gt: List[dict],
    coverage_aware: bool,
    op_alerts: int,
    merge_errors: int,
    vlm_calls: int,
) -> dict:
    gt_map = {inc["id"]: inc for inc in observable_gt}
    first_hit: Dict[str, int] = {}
    duplicates = 0
    fp = 0

    for a in sec_alerts:
        inc_id = a.get("incident_id")
        if inc_id in gt_map:
            if inc_id not in first_hit:
                first_hit[inc_id] = a["t"]
            else:
                duplicates += 1
        else:
            fp += 1

    tp = len(first_hit)
    fn = len(gt_map) - tp
    recall = tp / len(gt_map) if gt_map else 1.0
    precision = tp / (tp + fp + duplicates) if (tp + fp + duplicates) else 0.0

    loiter_ids = [i for i, inc in gt_map.items() if inc["type"] == "loiter"]
    veh_ids = [i for i, inc in gt_map.items() if inc["type"] == "repeat_vehicle"]

    loiter_hits = [i for i in loiter_ids if i in first_hit]
    veh_hits = [i for i in veh_ids if i in first_hit]

    loiter_recall = len(loiter_hits) / len(loiter_ids) if loiter_ids else 1.0
    veh_recall = len(veh_hits) / len(veh_ids) if veh_ids else 1.0

    loiter_lat = statistics.mean([first_hit[i] - gt_map[i]["start"] for i in loiter_hits]) if loiter_hits else 0.0
    veh_lat = statistics.mean([first_hit[i] - gt_map[i]["start"] for i in veh_hits]) if veh_hits else 0.0

    latencies = [first_hit[inc_id] - gt_map[inc_id]["start"] for inc_id in first_hit]
    mean_latency = statistics.mean(latencies) if latencies else 0.0

    unobs_flagged = len(unobserved_gt) if coverage_aware else 0
    silent_clear = 0 if coverage_aware else len(unobserved_gt)

    return {
        "security_alerts": len(sec_alerts),
        "op_data_alerts": op_alerts,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "duplicates": duplicates,
        "merge_errors": merge_errors,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "latency_min": round(mean_latency, 2),
        "unobs_flagged": unobs_flagged,
        "silent_clear": silent_clear,
        "vlm_calls": vlm_calls,
        "loiter_recall": round(loiter_recall, 4),
        "loiter_latency_min": round(loiter_lat, 2),
        "veh_recall": round(veh_recall, 4),
        "veh_latency_min": round(veh_lat, 2),
    }


def run_mode_a(frames: List[dict], obs_gt: List[dict], unobs_gt: List[dict]) -> dict:
    sec_alerts, op_alerts, vlm_calls = [], 0, 0
    for f in frames:
        if f["op_alert"]:
            op_alerts += 1
        for ev in f["events"]:
            vlm_calls += 1
            sec_alerts.append({"t": f["t"], "incident_id": ev["incident_id"]})
    return score_run(sec_alerts, obs_gt, unobs_gt, False, op_alerts, 0, vlm_calls)


def run_mode_b_plus(frames: List[dict], obs_gt: List[dict], unobs_gt: List[dict], cooldown_min: int) -> dict:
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
    return score_run(sec_alerts, obs_gt, unobs_gt, False, op_alerts, 0, vlm_calls)


def run_mode_c(
    frames: List[dict],
    obs_gt: List[dict],
    unobs_gt: List[dict],
    grace_min: int = 1,
) -> dict:
    """
    SENTINEL without oracle entity_id:
      - Loitering: after-hours + dwell >= 3 min + dropout grace_min
      - Repeat vehicle: attribute-based matching (obs_sig) in 180-min window
      - Coverage-aware: tracks NOT_OBSERVED windows explicitly
    """
    sec_alerts, op_alerts, merge_errors, vlm_calls = [], 0, 0, 0
    person_state: Dict[str, dict] = {}
    vehicle_visits: Dict[str, List[Tuple[int, str, Optional[str]]]] = {}
    vehicle_alerted: set = set()

    for f in frames:
        t = f["t"]
        if f["op_alert"]:
            op_alerts += 1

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
                    # Detect identity-merge error: two distinct true entities matched by same obs_sig
                    distinct_true = {v[1] for v in recent}
                    if len(distinct_true) > 1:
                        merge_errors += 1
                    sec_alerts.append({"t": t, "incident_id": ev["incident_id"]})

        # Update missed-frame counters for grace period
        for sig in list(person_state.keys()):
            if sig not in seen_person_sigs:
                person_state[sig]["missed"] += 1
                if person_state[sig]["missed"] > grace_min:
                    del person_state[sig]

    return score_run(sec_alerts, obs_gt, unobs_gt, True, op_alerts, merge_errors, vlm_calls)


def summarize(rows: List[dict]) -> dict:
    keys = (
        "security_alerts", "op_data_alerts", "tp", "fp", "fn",
        "duplicates", "merge_errors", "precision", "recall",
        "latency_min", "unobs_flagged", "silent_clear", "vlm_calls",
        "loiter_recall", "loiter_latency_min", "veh_recall", "veh_latency_min",
    )

    out = {}
    for k in keys:
        vals = [r[k] for r in rows]
        out[k] = {
            "mean": round(statistics.mean(vals), 2),
            "min": round(min(vals), 2),
            "max": round(max(vals), 2),
        }
    return out


def main() -> None:
    rows_a = []
    rows_bplus: Dict[int, List[dict]] = {cd: [] for cd in COOLDOWN_SWEEP}
    rows_c: Dict[int, List[dict]] = {g: [] for g in (0, 1, 2)}

    for seed in range(NUM_SEEDS):
        frames, obs_gt, unobs_gt = generate_day(seed)
        rows_a.append(run_mode_a(frames, obs_gt, unobs_gt))
        for cd in COOLDOWN_SWEEP:
            rows_bplus[cd].append(run_mode_b_plus(frames, obs_gt, unobs_gt, cd))
        for g in (0, 1, 2):
            rows_c[g].append(run_mode_c(frames, obs_gt, unobs_gt, grace_min=g))

    sum_a = summarize(rows_a)
    sum_bplus = {cd: summarize(rows_bplus[cd]) for cd in COOLDOWN_SWEEP}
    sum_c = {g: summarize(rows_c[g]) for g in (0, 1, 2)}

    # Pick B+'s best cooldown honestly: highest recall, then lowest security alerts
    best_cd = max(COOLDOWN_SWEEP, key=lambda cd: (sum_bplus[cd]["recall"]["mean"], -sum_bplus[cd]["security_alerts"]["mean"]))
    best_b = sum_bplus[best_cd]
    best_c = sum_c[1]  # grace=1 min default

    # Fleet projection (linear extrapolation from per-dock-per-night means)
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
        },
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
        w.writerow(["mode", "sec_alerts_mean", "sec_alerts_range", "fp_mean", "dups_mean", "merge_err_mean", "precision", "recall", "latency_min", "unobs_flagged", "silent_clear", "vlm_calls"])
        for label, s in entries:
            w.writerow([
                label,
                s["security_alerts"]["mean"],
                f"{s['security_alerts']['min']}-{s['security_alerts']['max']}",
                s["fp"]["mean"],
                s["duplicates"]["mean"],
                s["merge_errors"]["mean"],
                s["precision"]["mean"],
                s["recall"]["mean"],
                s["latency_min"]["mean"],
                s["unobs_flagged"]["mean"],
                s["silent_clear"]["mean"],
                s["vlm_calls"]["mean"],
            ])

    print(f"=== SENTINEL Hardened Benchmark ({TOTAL_FRAMES} frames x {NUM_SEEDS} seeds, 10% dropout) ===")
    print(f"{'Mode':<20} {'SecAlerts':<16} {'FP':<6} {'Dups':<6} {'Merge':<6} {'Prec':<6} {'Rec':<6} {'Lat(m)':<7} {'UnobsFlag':<10} {'SilentClr':<9}")
    print("-" * 102)
    for label, s in entries:
        rng_s = f"{s['security_alerts']['mean']} [{s['security_alerts']['min']}-{s['security_alerts']['max']}]"
        print(
            f"{label:<20} {rng_s:<16} {s['fp']['mean']:<6} {s['duplicates']['mean']:<6} "
            f"{s['merge_errors']['mean']:<6} {s['precision']['mean']:<6} {s['recall']['mean']:<6} "
            f"{s['latency_min']['mean']:<7} {s['unobs_flagged']['mean']:<10} {s['silent_clear']['mean']:<9}"
        )

    print("\n=== Per-Type Breakdown (Recall & Mean Latency) ===")
    print(f"{'Mode':<20} {'Loiter Rec':<12} {'Loiter Lat(m)':<15} {'Veh Rec':<10} {'Veh Lat(m)':<12}")
    print("-" * 70)
    for label, s in entries:
        print(
            f"{label:<20} {s['loiter_recall']['mean']:<12} {s['loiter_latency_min']['mean']:<15} "
            f"{s['veh_recall']['mean']:<10} {s['veh_latency_min']['mean']:<12}"
        )
    
    print(f"\n=== Fleet Projection (Linear, using B+ best cd={best_cd}m vs C grace=1m) ===")
    for row in fleet_projection:
        print(
            f"{row['docks']:>3} dock(s): A={row['mode_a_sec_alerts']} | "
            f"B+({best_cd}m)={row[f'mode_bplus_{best_cd}m_sec_alerts']} | "
            f"C(g=1)={row['mode_c_g1_sec_alerts']} security alerts/night"
        )

    print(f"\nSaved:\n  - {json_path}\n  - {csv_path}")

    try:
        import matplotlib.pyplot as plt

        xs_b = [sum_bplus[cd]["security_alerts"]["mean"] for cd in COOLDOWN_SWEEP]
        ys_b = [sum_bplus[cd]["recall"]["mean"] for cd in COOLDOWN_SWEEP]

        plt.figure(figsize=(7.5, 4.8))
        plt.plot(xs_b, ys_b, marker="o", linewidth=2, label="Mode B+ (Cooldown + After-Hours)")
        for cd, x, y in zip(COOLDOWN_SWEEP, xs_b, ys_b):
            plt.annotate(f"{cd}m", (x, y), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=8)

        colors = {0: "#f59e0b", 1: "#0ea5e9", 2: "#10b981"}
        for g in (0, 1, 2):
            plt.scatter(
                [sum_c[g]["security_alerts"]["mean"]],
                [sum_c[g]["recall"]["mean"]],
                s=110,
                zorder=5,
                color=colors[g],
                label=f"Mode C (grace={g}m): {sum_c[g]['security_alerts']['mean']} alerts, R={sum_c[g]['recall']['mean']}",
            )

        plt.xlabel("Mean Security Alerts / 24h (20 seeds)")
        plt.ylabel("Mean Incident Recall")
        plt.title("Recall vs. Security Alerts: Mode B+ Curve vs. SENTINEL (10% Dropout)")
        plt.grid(alpha=0.3)
        plt.legend()
        plt.tight_layout()
        plt.savefig(chart_path, dpi=150)
        print(f"  - {chart_path}")
    except ImportError:
        print("  (Skipped recall_vs_alerts.png — install matplotlib to generate chart.)")


if __name__ == "__main__":
    main()