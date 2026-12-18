import math
from typing import Any, Dict, List, Tuple

MIN_COVERAGE_RATIO = 0.35  # Below this, zone is treated as NOT_OBSERVED


def compute_camera_footprint(
    drone_x: float,
    drone_y: float,
    altitude_m: float,
    heading_deg: float,
    gimbal_pitch_deg: float,
    gimbal_yaw_deg: float,
    camera_fov_deg: float,
) -> Tuple[float, float, float, float]:
    """
    Simplified deterministic ground footprint (axis-aligned bounding box)
    projected from drone position, altitude, heading, gimbal yaw/pitch, and FOV.
    Returns (min_x, max_x, min_y, max_y) in local property meters.
    """
    total_yaw_rad = math.radians((heading_deg + gimbal_yaw_deg) % 360.0)
    # Effective ground reach based on pitch (0 deg = horizon, -90 deg = straight down)
    pitch_clamped = max(-89.0, min(-15.0, gimbal_pitch_deg))
    depression_rad = math.radians(abs(pitch_clamped))
    ground_distance = max(0.0, altitude_m / math.tan(depression_rad))

    center_x = drone_x + ground_distance * math.sin(total_yaw_rad)
    center_y = drone_y + ground_distance * math.cos(total_yaw_rad)

    half_span = max(8.0, altitude_m * math.tan(math.radians(camera_fov_deg / 2.0)))
    return (
        center_x - half_span,
        center_x + half_span,
        center_y - half_span,
        center_y + half_span,
    )


def box_overlap_ratio(
    footprint: Tuple[float, float, float, float],
    zone: Dict[str, Any],
) -> float:
    fx1, fx2, fy1, fy2 = footprint
    zx1, zx2 = zone["min_x"], zone["max_x"]
    zy1, zy2 = zone["min_y"], zone["max_y"]

    ix1, ix2 = max(fx1, zx1), min(fx2, zx2)
    iy1, iy2 = max(fy1, zy1), min(fy2, zy2)
    inter_area = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    zone_area = max(1e-6, (zx2 - zx1) * (zy2 - zy1))
    return round(min(1.0, inter_area / zone_area), 3)


def compute_reliability_confidence(
    coverage_ratio: float,
    battery_pct: float,
    wind_mps: float,
    gps_drift_m: float,
) -> float:
    """Adjusts observation confidence using simulated drone operational telemetry."""
    conf = min(1.0, 0.5 + 0.5 * coverage_ratio)
    if battery_pct < 20.0:
        conf -= 0.15
    if wind_mps > 12.0:
        conf -= 0.20
    if gps_drift_m > 2.5:
        conf -= 0.20
    return round(max(0.1, min(1.0, conf)), 2)


def evaluate_zone_coverage(
    telemetry: Dict[str, Any],
    zones: List[Dict[str, Any]],
    detections: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    footprint = compute_camera_footprint(
        drone_x=telemetry["drone_x"],
        drone_y=telemetry["drone_y"],
        altitude_m=telemetry["altitude_m"],
        heading_deg=telemetry["heading_deg"],
        gimbal_pitch_deg=telemetry["gimbal_pitch_deg"],
        gimbal_yaw_deg=telemetry["gimbal_yaw_deg"],
        camera_fov_deg=telemetry["camera_fov_deg"],
    )

    active_zones = {d["zone_id"] for d in detections}
    results = []
    for zone in zones:
        ratio = box_overlap_ratio(footprint, zone)
        if ratio < MIN_COVERAGE_RATIO:
            state = "NOT_OBSERVED"
            conf = 0.0
        elif zone["zone_id"] in active_zones:
            state = "OBSERVED_ACTIVITY"
            conf = compute_reliability_confidence(
                ratio,
                telemetry["battery_pct"],
                telemetry["wind_mps"],
                telemetry["gps_drift_m"],
            )
        else:
            state = "OBSERVED_CLEAR"
            conf = compute_reliability_confidence(
                ratio,
                telemetry["battery_pct"],
                telemetry["wind_mps"],
                telemetry["gps_drift_m"],
            )
        results.append(
            {
                "zone_id": zone["zone_id"],
                "coverage_ratio": ratio,
                "state": state,
                "confidence": conf,
            }
        )
    return results