"""Build privacy-safe training insights from already stored local records."""
from collections import Counter
from math import isfinite
from statistics import stdev


DIRECTIONS = ("return", "feed")
ZONES = ("深左", "深中", "深右", "浅左", "浅中", "浅右")
NON_COACHING_ISSUES = {"保持动作稳定", "没有获得可靠的动作数据"}
SWING_TONES = ("forehand", "backhand", "serve", "other")
SWING_METRIC_KEYS = (
    "elbow_angle_contact", "knee_min_hitting_side", "hip_shoulder_separation_max",
    "shoulder_rotation_range", "contact_side_reach", "finish_height",
    "trunk_lean_deg", "head_movement", "backswing_to_contact_s",
)
CONSISTENCY_METRICS = (
    ("knee_min_hitting_side", 14.0),
    ("hip_shoulder_separation_max", 10.0),
    ("contact_side_reach", 0.15),
    ("finish_height", 0.22),
    ("head_movement", 0.12),
    ("backswing_to_contact_s", 0.07),
)


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def _average(values):
    return sum(values) / len(values) if values else None


def _rounded(value, digits=1):
    return round(value, digits) if value is not None else None


def _stroke_tone(summary):
    for key in ("forehand", "backhand", "serve", "random"):
        if str(summary.get("stroke") or "").startswith(key):
            return key
    return "other"


def _swing_tone(row):
    text = f"{row.get('label') or ''} {row.get('guess') or ''}".lower()
    if "正手" in text or "forehand" in text:
        return "forehand"
    if "反手" in text or "backhand" in text:
        return "backhand"
    if "发球" in text or "serve" in text:
        return "serve"
    return "other"


def _valid_swing_rows(coaching):
    rows = coaching.get("swings")
    if not isinstance(rows, list):
        return None
    valid = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        quality = _number(row.get("pose_quality"))
        if quality is None or quality < 0.65:
            continue
        if not any(_number(row.get(key)) is not None for key in SWING_METRIC_KEYS):
            continue
        valid.append(row)
    return valid


def _group_consistency(rows):
    scores = []
    for key, tolerance in CONSISTENCY_METRICS:
        values = [value for row in rows if (value := _number(row.get(key))) is not None]
        if len(values) < 3:
            continue
        scores.append(max(0.0, 100.0 - 100.0 * stdev(values) / tolerance))
    if not scores:
        return None
    return _average(scores), len(scores)


def _consistency(rows):
    """Compute intra-stroke consistency (unbiased stdev) so mixed sessions don't mix strokes."""
    grouped = {}
    for row in rows:
        grouped.setdefault(_swing_tone(row), []).append(row)
    weighted_sum = 0.0
    weight_total = 0
    max_metrics = 0
    for group_rows in grouped.values():
        if len(group_rows) < 3:
            continue
        item = _group_consistency(group_rows)
        if item is None:
            continue
        group_score, metric_count = item
        weighted_sum += group_score * len(group_rows)
        weight_total += len(group_rows)
        max_metrics = max(max_metrics, metric_count)
    if weight_total <= 0:
        return None
    return {"score": round(weighted_sum / weight_total), "sample_swings": weight_total, "metrics": max_metrics}


def _swing_counts_for(summary, coaching):
    rows = _valid_swing_rows(coaching)
    counts = {key: 0 for key in SWING_TONES}
    if not rows:
        valid = max(0, int(_number(summary.get("valid_swings")) or 0))
        tone = _stroke_tone(summary)
        counts[tone if tone in counts else "other"] += valid
        return counts, valid, None
    for row in rows:
        counts[_swing_tone(row)] += 1
    return counts, len(rows), (_consistency(rows) if len(rows) >= 3 else None)


def _shot_summary(rows):
    result = {}
    for kind in DIRECTIONS:
        group = sorted(
            (row for row in rows if isinstance(row, dict) and row.get("kind") == kind),
            key=lambda row: row.get("_order") or ("", "", "", _number(row.get("t1")) or 0.0),
        )
        speeds = [value for row in group if (value := _number(row.get("speed"))) is not None]
        zones = [0] * len(ZONES)
        outside = 0
        for row in group:
            zone = row.get("zone")
            if isinstance(zone, int) and 0 <= zone < len(ZONES):
                zones[zone] += 1
            else:
                outside += 1
        hits = sum(bool(row.get("hit")) for row in group)
        speed_change = None
        if len(speeds) >= 6:
            speed_change = _average(speeds[-3:]) - _average(speeds[:3])
        result[kind] = {
            "count": len(group),
            "hits": hits,
            "hit_rate": round(100 * hits / len(group)) if group else None,
            "in_court": len(group) - outside,
            "in_court_rate": round(100 * (len(group) - outside) / len(group)) if group else None,
            "average_speed": _rounded(_average(speeds)),
            "speed_change": _rounded(speed_change),
            "zones": zones,
            "outside": outside,
        }
    return result


def build(records):
    """Return a compact, display-ready summary without mutating source data."""
    clean = []
    for record in records or []:
        summary = record.get("summary")
        if not isinstance(summary, dict):
            continue
        clean.append({
            "summary": summary,
            "coaching": record.get("coaching") if isinstance(record.get("coaching"), dict) else {},
            "shots": record.get("shots") if isinstance(record.get("shots"), list) else [],
        })
    clean.sort(key=lambda item: (str(item["summary"].get("training_date") or ""),
                                 str(item["summary"].get("created_at") or ""),
                                 str(item["summary"].get("id") or "")))

    days = set()
    total_valid = 0
    total_detailed = 0
    total_duration = 0.0
    total_confirmed = 0
    total_hits = 0
    total_in_court = 0
    stroke_counts = {key: 0 for key in SWING_TONES}
    consistency_sum = 0.0
    consistency_weight = 0
    consistency_sessions = 0
    consistency_swings = 0
    stroke_groups = {}
    focus = Counter()
    dimensions = {}
    all_shots = []
    trend = []
    scored = []
    last_counts = {key: 0 for key in SWING_TONES}
    last_consistency = None

    for item in clean:
        summary = item["summary"]
        coaching = item["coaching"]
        day = str(summary.get("training_date") or "")
        if day:
            days.add(day)
        valid = int(_number(summary.get("valid_swings")) or 0)
        detailed = int(_number(summary.get("detailed_swings", summary.get("valid_swings"))) or 0)
        total_valid += valid
        total_detailed += detailed
        total_duration += max(0.0, _number(summary.get("duration_s")) or 0)
        for shot in item["shots"]:
            if isinstance(shot, dict):
                all_shots.append({
                    **shot,
                    "_order": (
                        day,
                        str(summary.get("created_at") or ""),
                        str(summary.get("id") or ""),
                        _number(shot.get("t1")) or 0.0,
                    ),
                })
        score = _number(summary.get("score"))
        tone = _stroke_tone(summary)
        label = str(summary.get("stroke_label") or "待确认")
        group = stroke_groups.setdefault(tone, {"key": tone, "label": label, "sessions": 0,
                                               "valid_swings": 0, "scores": []})
        group["sessions"] += 1
        group["valid_swings"] += valid
        if score is not None:
            group["scores"].append(score)
        issue = str(summary.get("top_issue") or "").strip()
        if issue and issue not in NON_COACHING_ISSUES and "没有获得可靠" not in issue:
            focus[issue] += 1
        for dimension in coaching.get("dimensions") or []:
            if not isinstance(dimension, dict) or not dimension.get("key"):
                continue
            key = str(dimension["key"])
            stats = dimensions.setdefault(key, {"key": key, "label": str(dimension.get("label") or key),
                                                 "good": 0, "watch": 0, "info": 0, "unknown": 0})
            status = str(dimension.get("status") or "unknown")
            stats[status if status in stats else "unknown"] += 1
        if score is not None:
            point = {
                "id": str(summary.get("id") or ""),
                "date": day,
                "created_at": summary.get("created_at"),
                "score": round(score, 1),
                "stroke": tone,
                "stroke_label": label,
                "valid_swings": valid,
                "low_sample": valid < 3,
                "pose_detection_rate": _number(summary.get("pose_detection_rate")),
            }
            scored.append(point)
            trend.append(point)
        session_counts, counted_swings, consistency = _swing_counts_for(summary, coaching)
        for key in SWING_TONES:
            stroke_counts[key] += session_counts[key]
        if consistency is not None:
            consistency_sum += consistency["score"] * counted_swings
            consistency_weight += counted_swings
            consistency_sessions += 1
            consistency_swings += counted_swings
        last_counts = session_counts
        last_consistency = consistency

    total_shots = _shot_summary(all_shots)
    for kind in DIRECTIONS:
        total_confirmed += total_shots[kind]["count"]
        total_hits += total_shots[kind]["hits"]
        total_in_court += total_shots[kind]["in_court"]

    comparison = None
    if scored:
        latest_point = scored[-1]
        latest_tone = _stroke_tone({"stroke": latest_point["stroke"]})
        previous = next((point for point in reversed(scored[:-1])
                         if _stroke_tone({"stroke": point["stroke"]}) == latest_tone), None)
        if previous:
            comparison = {
                "delta": _rounded(latest_point["score"] - previous["score"]),
                "label": latest_point["stroke_label"],
                "latest_id": latest_point["id"],
                "previous_id": previous["id"],
                "previous_score": previous["score"],
                "previous_date": previous["date"],
                "latest_score": latest_point["score"],
                "latest_date": latest_point["date"],
            }

    mixes = []
    for group in stroke_groups.values():
        mixes.append({
            "key": group["key"],
            "label": group["label"],
            "sessions": group["sessions"],
            "valid_swings": group["valid_swings"],
            "average_score": _rounded(_average(group["scores"])),
        })
    mixes.sort(key=lambda row: (-row["sessions"], row["label"]))

    dimension_rows = list(dimensions.values())
    ranked = [row for row in dimension_rows if row["good"] > 0]
    strongest = max(ranked, key=lambda row: (row["good"], -row["watch"]), default=None)
    if strongest:
        observed = strongest["good"] + strongest["watch"] + strongest["info"]
        strongest = {**strongest, "stability_rate": round(100 * strongest["good"] / observed)}

    latest_summary = clean[-1]["summary"] if clean else None
    latest = None
    if latest_summary:
        latest = {key: latest_summary.get(key) for key in (
            "id", "training_date", "video_name", "stroke_label", "score", "valid_swings",
            "top_issue", "pose_detection_rate",
        )}
        latest_valid = max(0, int(_number(latest_summary.get("valid_swings")) or 0))
        latest_detailed = max(0, int(_number(latest_summary.get("detailed_swings", latest_valid)) or 0))
        latest.update({
            "total_swings": latest_summary.get("total_swings"),
            "detailed_swings": latest_summary.get("detailed_swings"),
            "valid_rate": min(100, round(100 * latest_valid / latest_detailed)) if latest_detailed else None,
            "stroke_counts": last_counts,
            "consistency": last_consistency,
            "shots": _shot_summary(clean[-1]["shots"]),
        })

    by_stroke = {}
    for point in scored:
        by_stroke.setdefault(point["stroke"], []).append(point)

    return {
        "version": 1,
        "totals": {
            "sessions": len(clean),
            "days": len(days),
            "valid_swings": total_valid,
            "detailed_swings": total_detailed,
            "video_minutes": round(total_duration / 60, 1),
            "confirmed_shots": total_confirmed,
            "confirmed_hits": total_hits,
            "confirmed_hit_rate": round(100 * total_hits / total_confirmed) if total_confirmed else None,
            "confirmed_in_court": total_in_court,
            "confirmed_in_court_rate": round(100 * total_in_court / total_confirmed) if total_confirmed else None,
            "valid_rate": min(100, round(100 * total_valid / total_detailed)) if total_detailed else None,
            "stroke_counts": stroke_counts,
            "consistency": {
                "score": round(consistency_sum / consistency_weight),
                "sessions": consistency_sessions,
                "swings": consistency_swings,
            } if consistency_weight else None,
        },
        "latest": latest,
        "comparison": comparison,
        "trend": trend[-12:],
        "trend_by_stroke": {key: rows[-12:] for key, rows in by_stroke.items()},
        "stroke_mix": mixes,
        "focus": [{"title": title, "count": count} for title, count in focus.most_common(3)],
        "dimensions": dimension_rows,
        "strongest": strongest,
        "shots": total_shots,
    }
