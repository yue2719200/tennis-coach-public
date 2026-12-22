"""Estimate court-plane movement from full-video pose samples and court corners."""

from datetime import datetime
import json
from math import hypot, isfinite
from pathlib import Path
from statistics import median

import cv2
import numpy as np


COURT_CORNERS = np.float32([[0, 0], [8.23, 0], [8.23, 23.77], [0, 23.77]])
CENTER_X = 8.23 / 2
CALIBRATION_FILE = "court_calibration.json"
STILL_SPEED_THRESHOLD = 0.35


def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _corners(values):
    if not isinstance(values, list) or len(values) != 4:
        raise ValueError("需要四个单打场角。")
    points = []
    for pair in values:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("场角格式不正确。")
        x, y = float(pair[0]), float(pair[1])
        if not (0 <= x <= 1 and 0 <= y <= 1):
            raise ValueError("场角必须在画面范围内。")
        points.append([x, y])
    points = np.float32(points)
    if not cv2.isContourConvex(points) or cv2.contourArea(points) < 0.015:
        raise ValueError("场角范围太小或顺序不正确。")
    return points


def _leg_point(pose, indices):
    pts = []
    for index in indices:
        if index >= len(pose):
            continue
        item = pose[index]
        if isinstance(item, list) and len(item) >= 3 and float(item[2]) >= 0.35:
            pts.append((float(item[0]), float(item[1])))
    if not pts:
        return None
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


def _ankle_point(pose, prev_half_offset=None):
    """Estimate ground-contact midpoint using ankle/heel/foot landmarks with single-leg jump guard."""
    if not isinstance(pose, list) or len(pose) < 29:
        return None, prev_half_offset
    left = _leg_point(pose, (27, 29, 31))
    right = _leg_point(pose, (28, 30, 32))
    if left and right:
        mid = ((left[0] + right[0]) / 2.0, (left[1] + right[1]) / 2.0)
        half_offset = ((right[0] - left[0]) / 2.0, (right[1] - left[1]) / 2.0)
        if hypot(*half_offset) > 0.12:
            half_offset = prev_half_offset
        return mid, half_offset
    if left:
        if prev_half_offset:
            return (left[0] + prev_half_offset[0], left[1] + prev_half_offset[1]), prev_half_offset
        return left, prev_half_offset
    if right:
        if prev_half_offset:
            return (right[0] - prev_half_offset[0], right[1] - prev_half_offset[1]), prev_half_offset
        return right, prev_half_offset
    return None, prev_half_offset


def _smooth_positions(positions):
    smoothed = []
    for index, (time_s, x, y) in enumerate(positions):
        nearby = [
            row for row in positions[max(0, index - 2):index + 3]
            if abs(row[0] - time_s) <= 0.28
        ]
        smoothed.append((time_s, median(row[1] for row in nearby), median(row[2] for row in nearby)))
    return smoothed


def _lateral(x):
    if x < 2.74:
        return "left"
    if x > 5.49:
        return "right"
    return "center"


def _depth_band(y, near_side):
    distance_from_baseline = (23.77 - y) if near_side else y
    toward_net = distance_from_baseline / 11.885
    if toward_net < 0.1:
        return "back", 0
    if toward_net < 0.45:
        return "mid_back", 1
    if toward_net < 0.8:
        return "mid_front", 2
    return "front", 3


def _recovery_times(smoothed, swings):
    """Estimate recovery time to center only for swings struck away from center."""
    values = []
    for swing in swings or []:
        try:
            start = float(swing.get("time_s"))
        except (TypeError, ValueError):
            continue
        hit_candidates = [row for row in smoothed if abs(row[0] - start) <= 0.25]
        if hit_candidates:
            hit_row = min(hit_candidates, key=lambda row: abs(row[0] - start))
            if abs(hit_row[1] - CENTER_X) <= 1.35:
                continue
        for time_s, x, _ in smoothed:
            if start + 0.05 <= time_s <= start + 5.0 and abs(x - CENTER_X) <= 1.35:
                values.append(round(time_s - start, 2))
                break
    values.sort()
    if not values:
        return None
    middle = len(values) // 2
    return round(values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2, 2)


def _smoothed_peak_speed(moving_segments):
    """Compute peak speed over a short 0.35s sliding window to reject single-frame spikes."""
    if not moving_segments:
        return 0.0
    if len(moving_segments) < 3:
        return max(seg[2] for seg in moving_segments)
    best = 0.0
    for i in range(len(moving_segments)):
        t_start = moving_segments[i][0]
        dist = 0.0
        dur = 0.0
        for j in range(i, len(moving_segments)):
            if moving_segments[j][0] - t_start > 0.35 and dur >= 0.15:
                break
            dist += moving_segments[j][1]
            dur += moving_segments[j][3]
        if dur >= 0.10:
            best = max(best, dist / dur)
    return best if best > 0 else max(seg[2] for seg in moving_segments)


def analyze_tracking(tracking, corners, swings=None):
    source = tracking if isinstance(tracking, dict) else {}
    samples = source.get("samples")
    if not isinstance(samples, list) or len(samples) < 2:
        return {"version": 1, "available": False, "reason": "全片骨骼样本不足，无法计算跑动指标。"}
    image_corners = _corners(corners)
    transform = cv2.getPerspectiveTransform(image_corners, COURT_CORNERS)

    positions = []
    prev_half_offset = None
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        ankle, prev_half_offset = _ankle_point(sample.get("pose"), prev_half_offset)
        if ankle is None:
            continue
        denom = float(transform[2, 0] * ankle[0] + transform[2, 1] * ankle[1] + transform[2, 2])
        if abs(denom) < 1e-4:
            continue
        point = np.float32([[ankle[0], ankle[1]]]).reshape(1, 1, 2)
        projected = cv2.perspectiveTransform(point, transform).reshape(2)
        x, y = float(projected[0]), float(projected[1])
        if not (isfinite(x) and isfinite(y) and -4.0 <= x <= 12.23 and -5.0 <= y <= 28.77):
            continue
        try:
            time_s = float(sample.get("t"))
        except (TypeError, ValueError):
            continue
        positions.append((time_s, x, y))
    positions.sort(key=lambda row: row[0])

    unique = []
    for row in positions:
        if not unique or row[0] - unique[-1][0] >= 0.025:
            unique.append(row)
    smoothed = _smooth_positions(unique)
    if len(smoothed) < 3:
        return {"version": 1, "available": False, "reason": "有效脚踝投影样本不足，请确认人物全身入镜并重新标定场角。"}

    near_side = median(row[2] for row in smoothed) >= 11.885
    distance_m = 0.0
    moving_time = 0.0
    moving_distance = 0.0
    observed_time = 0.0
    moving_segments = []
    lateral_seconds = {"left": 0.0, "center": 0.0, "right": 0.0}
    depth_seconds = {"back": 0.0, "mid_back": 0.0, "mid_front": 0.0, "front": 0.0}
    heat = [[0.0, 0.0, 0.0] for _ in range(4)]
    lateral_index = {"left": 0, "center": 1, "right": 2}

    for previous, current in zip(smoothed, smoothed[1:]):
        dt = current[0] - previous[0]
        if not (0.025 <= dt <= 0.8):
            continue
        step = hypot(current[1] - previous[1], current[2] - previous[2])
        speed = step / dt
        if speed > 9.5:
            continue
        observed_time += dt
        if speed >= STILL_SPEED_THRESHOLD:
            distance_m += step
        if speed >= 0.6:
            moving_time += dt
            moving_distance += step
            moving_segments.append((current[0], step, speed, dt))
        side = _lateral((current[1] + previous[1]) / 2)
        band, band_index = _depth_band((current[2] + previous[2]) / 2, near_side)
        lateral_seconds[side] += dt
        depth_seconds[band] += dt
        heat[band_index][lateral_index[side]] += dt

    if observed_time <= 0.1 or not moving_segments:
        return {"version": 1, "available": False, "reason": "没有形成连续可用的跑动轨迹。"}

    def share(mapping):
        total = sum(mapping.values()) or 1.0
        return {key: round(100 * value / total) for key, value in mapping.items()}

    heat_percent = [
        [round(100 * value / observed_time) for value in row]
        for row in heat
    ]
    coverage = round(len(positions) / max(1, len(samples)), 3)
    avg_speed_kmh = round(moving_distance / moving_time * 3.6, 1) if moving_time > 0.1 else 0.0
    peak_speed_kmh = round(max(avg_speed_kmh, _smoothed_peak_speed(moving_segments) * 3.6), 1)
    return {
        "version": 1,
        "available": True,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "total_samples": len(samples),
        "valid_samples": len(positions),
        "coverage": coverage,
        "duration_s": round(smoothed[-1][0] - smoothed[0][0], 1),
        "distance_m": round(distance_m, 1),
        "moving_time_s": round(moving_time, 1),
        "average_speed_kmh": avg_speed_kmh,
        "peak_speed_kmh": peak_speed_kmh,
        "center_return_time_s": _recovery_times(smoothed, swings),
        "lateral_share": share(lateral_seconds),
        "depth_share": share(depth_seconds),
        "heatmap": heat_percent,
        "near_side": "near" if near_side else "far",
        "note": "由全片脚踝/足部姿态投影到已标定球场平面估算（已过滤站立微抖动），受遮挡、场角误差和步伐幅度影响，仅适合同机位趋势参考。",
    }


def load_corners(session_dir):
    session_dir = Path(session_dir)
    calib = _read_json(session_dir / CALIBRATION_FILE)
    if isinstance(calib, dict) and isinstance(calib.get("corners"), list) and len(calib["corners"]) == 4:
        return calib["corners"]
    court_rows = _read_json(session_dir / "court.json", [])
    if isinstance(court_rows, list):
        for row in court_rows:
            if isinstance(row, dict) and isinstance(row.get("corners"), list) and len(row["corners"]) == 4:
                return row["corners"]
    return None


def analyze_session(session_dir):
    session_dir = Path(session_dir)
    tracking = _read_json(session_dir / "tracking.json")
    if not tracking:
        return {"version": 1, "available": False, "reason": "缺少 tracking.json。"}
    corners = load_corners(session_dir)
    if not corners:
        return {"version": 1, "available": False, "reason": "尚未标定球场四角。在球路实验室完成四角标定后，本地即可立即计算跑动与步法热力图。"}
    analysis = _read_json(session_dir / "analysis.json", {}) or {}
    try:
        result = analyze_tracking(tracking, corners, analysis.get("swings") or [])
    except ValueError as exc:
        return {"version": 1, "available": False, "reason": str(exc)}
    result["court_corners"] = corners
    return result
