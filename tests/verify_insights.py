"""Unit checks for the v0.5 training-insights aggregation."""
import copy

import insights


def session(sid, day, score, stroke="forehand", valid=4, duration=60, issue="", dims=None):
    return {
        "summary": {
            "id": sid,
            "training_date": day,
            "created_at": f"{day}T10:00:00",
            "stroke": stroke,
            "stroke_label": {"forehand": "正手", "backhand": "反手", "serve": "发球", "random": "随机混合"}.get(stroke, "待确认"),
            "score": score,
            "valid_swings": valid,
            "detailed_swings": valid,
            "duration_s": duration,
            "top_issue": issue,
            "pose_detection_rate": .8,
        },
        "coaching": {"dimensions": dims or []},
        "shots": [],
    }


def dim(key, label, status):
    return {"key": key, "label": label, "status": status}


empty = insights.build([])
assert empty["totals"]["sessions"] == 0 and empty["trend"] == []
assert empty["comparison"] is None and empty["strongest"] is None and empty["focus"] == []
assert empty["shots"]["return"]["count"] == 0 and empty["shots"]["feed"]["hit_rate"] is None
print("PASS empty library")

records = []
for index in range(14):
    day = f"2026-11-{index + 1:02d}"
    dims = [
        dim("rotation", "转体引拍", "good"),
        dim("rotation", "转体引拍", "good"),
        dim("rotation", "转体引拍", "good"),
        dim("rotation", "转体引拍", "good"),
        dim("rotation", "转体引拍", "good"),
        dim("rotation", "转体引拍", "good"),
        dim("rotation", "转体引拍", "watch"),
        dim("rotation", "转体引拍", "info"),
        dim("rotation", "转体引拍", "unknown"),
        dim("rotation", "转体引拍", "unknown"),
    ]
    item = session(f"s{index:02d}", day, 60 + index, "forehand" if index % 3 else "backhand",
                   valid=index + 1, duration=120, issue="击球前屈膝蓄力偏少" if index % 2 else "保持动作稳定",
                   dims=dims)
    records.append(item)
records.append(session("bad-data", "2026-12-10", None, "serve", valid=0, duration=-5,
                       issue="没有获得可靠的动作数据", dims=[dim("stance", "蓄力屈膝", "unknown")]))
records.append({"summary": "not a dict"})
records.append({"summary": {"id": "nodims", "training_date": "2026-12-11", "score": "bad"}})

data = insights.build(copy.deepcopy(records))
assert data["totals"]["sessions"] == 16, data["totals"]
assert data["totals"]["days"] == 16
assert len(data["trend"]) == 12 and data["trend"][0]["id"] == "s02" and data["trend"][-1]["id"] == "s13"
assert [point["score"] for point in data["trend"]] == sorted(point["score"] for point in data["trend"])
assert data["latest"]["id"] == "nodims"
assert data["comparison"]["label"] == "正手"
assert data["comparison"]["latest_score"] == 73.0 and data["comparison"]["previous_score"] == 71.0
assert data["comparison"]["delta"] == 2.0 and data["comparison"]["previous_date"] == "2026-11-12"
print("PASS trend window, same-type comparison and missing scores")

assert data["focus"] == [{"title": "击球前屈膝蓄力偏少", "count": 7}], data["focus"]
rotation = next(row for row in data["dimensions"] if row["key"] == "rotation")
assert (rotation["good"], rotation["watch"], rotation["info"], rotation["unknown"]) == (84, 14, 14, 28), rotation
assert data["strongest"]["key"] == "rotation"
assert data["strongest"]["stability_rate"] == 75, data["strongest"]
assert next(row for row in data["dimensions"] if row["key"] == "stance")["unknown"] == 1
print("PASS focus filtering, status counts and observed-only stability rate")

shots = []
for index, speed in enumerate([80, 81, 82, 84, 85, 86]):
    shots.append({"kind": "return", "hit": index in (1, 2, 4), "zone": index, "speed": speed, "t1": index})
shots += [
    {"kind": "feed", "hit": True, "zone": 2, "speed": 60, "t1": 0},
    {"kind": "feed", "hit": False, "zone": None, "speed": 62, "t1": 1},
    {"kind": "feed", "hit": False, "zone": 9, "speed": None, "t1": 2},
    {"kind": "other", "hit": True, "zone": 0, "speed": 99, "t1": 0},
    "bad row",
]
data = insights.build([{"summary": {"id": "a", "training_date": "2026-12-01", "stroke": "forehand", "score": 80},
                        "coaching": {}, "shots": shots}])
ret = data["shots"]["return"]
assert (ret["count"], ret["hits"], ret["hit_rate"], ret["average_speed"]) == (6, 3, 50, 83.0), ret
assert ret["speed_change"] == 4.0 and sum(ret["zones"]) == 6 and ret["outside"] == 0
feed = data["shots"]["feed"]
assert (feed["count"], feed["hits"], feed["hit_rate"], feed["speed_change"]) == (3, 1, 33, None), feed
assert feed["zones"] == [0, 0, 1, 0, 0, 0] and feed["outside"] == 2 and feed["average_speed"] == 61.0
assert data["totals"]["confirmed_shots"] == 9 and data["totals"]["confirmed_hits"] == 4
assert data["totals"]["confirmed_hit_rate"] == 44
assert ret["in_court"] == 6 and ret["in_court_rate"] == 100
assert feed["in_court"] == 1 and feed["in_court_rate"] == 33
assert data["totals"]["confirmed_in_court"] == 7 and data["totals"]["confirmed_in_court_rate"] == 78
print("PASS confirmed-shot aggregation, zones, speed and non-shot filtering")


def swing(tone, quality=0.9, knee=120.0):
    label = {"forehand": "正手", "backhand": "反手", "serve": "发球"}[tone]
    return {
        "label": label,
        "guess": tone,
        "pose_quality": quality,
        "knee_min_hitting_side": knee,
        "hip_shoulder_separation_max": 20.0,
        "contact_side_reach": 0.7,
        "finish_height": 0.1,
        "head_movement": 0.1,
        "backswing_to_contact_s": 0.14,
    }


def with_swings(sid, day, stroke, rows, valid=None):
    item = session(sid, day, 80, stroke, valid=len(rows) if valid is None else valid)
    item["coaching"]["swings"] = rows
    return item


mixed_rows = [
    swing("forehand", knee=120), swing("forehand", knee=120), swing("forehand", knee=120),
    swing("backhand", knee=120), swing("backhand", knee=120),
    swing("forehand", quality=0.2),
    {"label": "反手", "guess": "backhand", "pose_quality": 0.9},
]
mixed = insights.build([
    with_swings("mix", "2026-12-12", "random", mixed_rows, valid=7),
    {"summary": {"id": "legacy", "training_date": "2026-12-13", "stroke": "serve", "score": 72,
                 "valid_swings": 5, "detailed_swings": 5}, "coaching": {}, "shots": []},
])
assert mixed["latest"] is None or mixed["latest"]["id"] == "legacy"
assert mixed["latest"]["stroke_counts"] == {"forehand": 0, "backhand": 0, "serve": 5, "other": 0}
assert mixed["latest"]["consistency"] is None
assert mixed["totals"]["stroke_counts"] == {"forehand": 3, "backhand": 2, "serve": 5, "other": 0}
assert mixed["totals"]["consistency"] == {"score": 100, "sessions": 1, "swings": 5}
assert [point["stroke"] for point in mixed["trend_by_stroke"]["random"]] == ["random"]
assert [point["stroke"] for point in mixed["trend_by_stroke"]["serve"]] == ["serve"]
print("PASS per-swing stroke counts, quality filtering, consistency and legacy fallback")

two = insights.build([with_swings("two", "2026-12-14", "forehand", [swing("forehand"), swing("forehand")], valid=2)])
assert two["latest"]["consistency"] is None
assert two["totals"]["consistency"] is None
three = insights.build([with_swings(
    "three", "2026-12-15", "backhand",
    [swing("backhand", knee=120), swing("backhand", knee=128), swing("backhand", knee=136)],
    valid=3,
)])
assert three["latest"]["stroke_counts"]["backhand"] == 3
assert three["latest"]["consistency"]["sample_swings"] == 3
assert three["latest"]["consistency"]["metrics"] == 6
assert 80 < three["latest"]["consistency"]["score"] < 100, three["latest"]["consistency"]
assert three["trend_by_stroke"] == {"backhand": three["trend"]}
print("PASS same-session consistency threshold and per-stroke trend separation")

print("ALL V0.5 INSIGHTS CHECKS PASSED")
