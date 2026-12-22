"""Focused checks for v0.8.1: stroke-aware coaching, conservative auto labels and edit recalculation."""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import coaching
import coach_report


ROOT = Path(__file__).resolve().parent.parent
BUNDLE = ROOT / "bundle"
SCRIPTS = BUNDLE / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def power_chain(status="watch", pattern="arm_early"):
    return {
        "available": True,
        "status": status,
        "pattern": pattern,
        "matched": 1 if status == "watch" else 4,
        "pair_total": 4,
        "available_swings": 1,
        "total_valid": 1,
        "order_label": "肩 → 肘 → 手 → 膝 → 髋",
        "headline": "上肢峰值偏早",
        "evidence": "合成时序证据",
        "cue": "先让髋肩启动",
        "note": coaching.POWER_CHAIN_DISCLAIMER,
        "confidence": "medium",
    }


def make_swing(sid, guess="forehand", confidence="medium", metrics=None, chain_status="watch"):
    base = {
        "elbow_angle_contact": 120.0,
        "knee_min_hitting_side": 158.0,
        "knee_min_other_side": 150.0,
        "hip_shoulder_separation_max": 10.0,
        "shoulder_rotation_range": 22.0,
        "contact_side_reach": 0.52,
        "contact_height": 0.62,
        "finish_height": -0.10,
        "trunk_lean_deg": 20.0,
        "head_movement": 0.30,
        "backswing_to_contact_s": 0.12,
    }
    if metrics:
        base.update(metrics)
    return {
        "id": sid,
        "time_s": 3.0 + sid,
        "guess": guess,
        "guess_confidence": confidence,
        "pose_quality": 0.86,
        "metrics": base,
        "power_chain": power_chain(status=chain_status),
    }


def make_analysis(swings):
    return {
        "video": {"file": "source.mp4", "fps": 30, "duration_s": 10.0},
        "racket_hand": "right",
        "pose_detection_rate": 0.86,
        "swings_detected": len(swings),
        "swings": swings,
    }


def test_stroke_specific_coaching():
    swings = [make_swing(0), make_swing(1)]
    analysis = make_analysis(swings)
    reports = {}
    for hint, label in (("forehand", "正手"), ("backhand", "反手"), ("serve", "发球"), ("random", "随机混合")):
        report = coaching.build_coaching(analysis, {"stroke_hint": hint, "scene": "ball_machine"})
        reports[hint] = report
        assert report["stroke"] == hint and report["stroke_label"] == label
        assert report["stroke_source"] == "user"
        assert f"本次按「{label}」规则分析" in report["summary"]
        assert f"击球类型：{label}（用户指定" in report["ai_brief"]

    titles = [tuple(item["title"] for item in reports[key]["issues"][:3]) for key in ("forehand", "backhand", "serve", "random")]
    assert len(set(titles)) == 4, titles
    assert "反手击球前屈膝蓄力偏少" in titles[1]
    assert "发球蹬地蓄力偏少" in titles[2]
    assert "混合训练中击球前蓄力不足" in titles[3]
    plans = [tuple(item["title"] for item in reports[key]["training_plan"]) for key in ("forehand", "backhand", "serve", "random")]
    assert len(set(plans)) == 4, plans
    assert "混合训练" in reports["random"]["summary"]

    serve_dims = {item["key"]: item["label"] for item in reports["serve"]["dimensions"]}
    assert serve_dims["stance"] == "蹬地蓄力" and serve_dims["contact"] == "向上击球伸展", serve_dims
    backhand_dims = {item["key"]: item["label"] for item in reports["backhand"]["dimensions"]}
    assert backhand_dims["rotation"] == "转肩引拍", backhand_dims

    # Backhand uses a 0.50 reach threshold while forehand keeps 0.55.
    fore_contact = next(item for item in reports["forehand"]["dimensions"] if item["key"] == "contact")
    back_contact = next(item for item in reports["backhand"]["dimensions"] if item["key"] == "contact")
    assert fore_contact["status"] == "watch" and back_contact["status"] == "good"
    # Serve scores contact height rather than side reach.
    serve_contact = next(item for item in reports["serve"]["dimensions"] if item["key"] == "contact")
    assert serve_contact["value"] == 0.6 and serve_contact["status"] == "watch"
    serve_high = coaching.build_coaching(
        make_analysis([make_swing(0, metrics={"contact_height": 1.32})]),
        {"stroke_hint": "serve", "scene": "ball_machine"},
    )
    high_contact = next(item for item in serve_high["dimensions"] if item["key"] == "contact")
    assert high_contact["status"] == "good"
    print("PASS stroke-specific issues, plans, dimensions and thresholds")


def test_auto_classification_and_swing_labels():
    # Low-confidence auto guesses must stay unknown instead of defaulting to forehand.
    low = make_analysis([make_swing(0, guess="forehand", confidence="low")])
    notes = coaching.build_coaching(low, {"stroke_hint": "auto", "scene": "court"})
    assert notes["stroke"] == "unknown" and notes["stroke_source"] == "auto"
    assert "自动分类置信度不足" in notes["summary"]
    assert notes["swings"][0]["label"] == "待确认"

    # Two consistent medium-confidence backhands resolve to the backhand family.
    backhands = make_analysis([
        make_swing(0, guess="backhand_two_handed", confidence="medium"),
        make_swing(1, guess="backhand_two_handed", confidence="medium"),
    ])
    notes = coaching.build_coaching(backhands, {"stroke_hint": "auto", "scene": "court"})
    assert notes["stroke"] == "backhand" and notes["stroke_label"] == "反手", notes["stroke"]
    assert notes["swings"][0]["label"] == "双手反手"

    # A clear overhead/serve guess maps to the serve rule family.
    serve = make_analysis([make_swing(0, guess="serve_or_overhead", confidence="high")])
    notes = coaching.build_coaching(serve, {"stroke_hint": "auto", "scene": "court"})
    assert notes["stroke"] == "serve" and notes["stroke_label"] == "发球"

    # Legacy swings without guess_confidence remain compatible with older records.
    legacy = make_analysis([{k: v for k, v in make_swing(0, guess="forehand").items() if k != "guess_confidence"}])
    notes = coaching.build_coaching(legacy, {"stroke_hint": "auto", "scene": "court"})
    assert notes["stroke"] == "forehand" and notes["stroke_source"] == "auto"

    # User hints override every swing label; random preserves per-swing auto labels.
    mixed = make_analysis([
        make_swing(0, guess="forehand", confidence="medium"),
        make_swing(1, guess="backhand_two_handed", confidence="medium"),
        make_swing(2, guess="unknown", confidence="low"),
    ])
    for hint, label in (("forehand", "正手"), ("backhand", "反手"), ("serve", "发球")):
        notes = coaching.build_coaching(mixed, {"stroke_hint": hint, "scene": "court"})
        assert [row["label"] for row in notes["swings"]] == [label, label, label]
        assert all(row["stroke_source"] == "user" for row in notes["swings"])
    random_notes = coaching.build_coaching(mixed, {"stroke_hint": "random", "scene": "court"})
    assert [row["label"] for row in random_notes["swings"]] == ["正手", "双手反手", "待确认"]
    assert [row["stroke_source"] for row in random_notes["swings"]] == ["auto", "auto", "auto"]
    print("PASS conservative auto labels, legacy compatibility and per-swing labels")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def call(base, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(base + "/api/" + path, data=data, method="POST" if body is not None else "GET")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=8) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch(base, path):
    with urllib.request.urlopen(base + path, timeout=8) as response:
        return response.read()


def create_record(records, session_id):
    folder = records / session_id
    folder.mkdir(parents=True)
    analysis = make_analysis([
        make_swing(0, guess="forehand", confidence="medium"),
        make_swing(1, guess="forehand", confidence="medium"),
    ])
    for swing in analysis["swings"]:
        swing_dir = folder / "swings" / f"s{swing['id']:02d}"
        swing_dir.mkdir(parents=True)
        (swing_dir / "landmarks.json").write_text('{"frame_size":[180,240],"frames":{}}', encoding="utf-8")
    meta = {
        "training_date": "2026-12-20",
        "created_at": "2026-12-20T22:00:00",
        "video_name": "合成分类测试.mp4",
        "source_file": "source.mp4",
        "stroke_hint": "forehand",
        "scene": "ball_machine",
        "hand": "right",
    }
    (folder / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
    (folder / "session_meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    coach_report.generate_session(folder, meta)
    return folder


def test_edit_recalculates():
    temp_root = Path(tempfile.mkdtemp(prefix="verify81-", dir=ROOT)).resolve()
    home = temp_root / "home"
    records = temp_root / "records"
    session_id = "20261220-edit0001"
    try:
        home.mkdir()
        records.mkdir()
        folder = create_record(records, session_id)
        port = free_port()
        env = dict(os.environ, TENNIS_COACH_HOME=str(home), PYTHONIOENCODING="utf-8")
        python = BUNDLE / "pythonw.exe"
        if not python.is_file():
            python = BUNDLE / "python.exe"
        if not python.is_file():
            python = Path(sys.executable)
        proc = subprocess.Popen(
            [str(python), "-B", "-X", "utf8", str(SCRIPTS / "studio.py"),
             "--no-browser", "--port", str(port)],
            cwd=str(BUNDLE), env=env,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(60):
                try:
                    if call(base, "health")["version"] == "0.9.0":
                        break
                except OSError:
                    time.sleep(0.15)
            else:
                raise RuntimeError("studio did not start")
            call(base, "settings", {"records_dir": str(records), "migrate": False})

            detail = call(base, f"sessions/{session_id}")
            assert detail["summary"]["stroke"] == "forehand"
            assert detail["summary"]["stroke_source"] == "user"
            assert detail["summary"]["top_issue"] == "转体引拍幅度偏小"

            expected = {
                "backhand": ("反手", "反手转肩引拍不足", "反手击球前屈膝蓄力偏少"),
                "serve": ("发球", "发球转体与肩髋分离不足", "发球蹬地蓄力偏少"),
                "random": ("随机混合", "混合训练中转体引拍不足", "混合训练中击球前蓄力不足"),
            }
            for hint, (label, top_issue, stance_issue) in expected.items():
                call(base, f"sessions/{session_id}/edit",
                     {"training_date": "2026-12-21", "stroke_hint": hint, "scene": "court"})
                detail = call(base, f"sessions/{session_id}")
                assert detail["meta"]["stroke_hint"] == hint
                assert detail["summary"]["stroke"] == hint and detail["summary"]["stroke_label"] == label
                assert detail["summary"]["training_date"] == "2026-12-21" and detail["summary"]["scene"] == "court"
                assert detail["summary"]["top_issue"] == top_issue, detail["summary"]["top_issue"]
                assert any(item["title"] == stance_issue for item in detail["coaching"]["issues"])
                assert f"本次按「{label}」规则分析" in detail["coaching"]["summary"]
                if hint == "random":
                    assert [row["label"] for row in detail["coaching"]["swings"]] == ["正手", "正手"]
                else:
                    assert all(row["label"] == label for row in detail["coaching"]["swings"])
                report = fetch(base, detail["report_url"]).decode("utf-8")
                assert top_issue in report and f"本次按「{label}」规则分析" in report
                on_disk = json.loads((folder / "session.json").read_text(encoding="utf-8"))
                assert on_disk["summary"]["stroke"] == hint and on_disk["meta"]["stroke_hint"] == hint

            # Switching back to auto lets the stored auto guess drive the rules again.
            call(base, f"sessions/{session_id}/edit",
                 {"training_date": "2026-12-21", "stroke_hint": "auto", "scene": "ball_machine"})
            detail = call(base, f"sessions/{session_id}")
            assert detail["summary"]["stroke"] == "forehand" and detail["summary"]["stroke_source"] == "auto"
            assert detail["summary"]["top_issue"] == "转体引拍幅度偏小"
            print("PASS edit API recalculates summary, issues, plan, report and session.json")
        finally:
            request = home / "close-studio.request"
            request.write_text("verify81", encoding="utf-8")
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    proc.kill()
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def main():
    test_stroke_specific_coaching()
    test_auto_classification_and_swing_labels()
    test_edit_recalculates()
    print("ALL V0.8.1 CHECKS PASSED")


if __name__ == "__main__":
    main()
