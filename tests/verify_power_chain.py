"""Focused checks for v0.7.0: power-chain timing and single-session deletion."""

import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bundle" / "scripts"))

import numpy as np

import analyze_video
import cloud_coach
import coach_report
import coaching


BUNDLE = ROOT / "bundle"


def sigmoid(value, center, width):
    return 1.0 / (1.0 + math.exp(-(value - center) / width))


def synthetic_world(time_s, arm_early=False):
    centers = {
        "hip": -0.10 if arm_early else -0.25,
        "shoulder": -0.30 if arm_early else -0.15,
        "elbow": -0.22 if arm_early else -0.06,
        "hand": -0.15 if arm_early else -0.02,
    }
    world = np.zeros((33, 3), float)
    hip_angle = 30 * sigmoid(time_s, centers["hip"], 0.06)
    shoulder_angle = 48 * sigmoid(time_s, centers["shoulder"], 0.06)
    elbow_angle = 92 + 42 * sigmoid(time_s, centers["elbow"], 0.05)
    knee_angle = 105 + 35 * sigmoid(time_s, -0.35, 0.06)
    hip_vec = np.array([math.cos(math.radians(hip_angle)), 0, math.sin(math.radians(hip_angle))])
    shoulder_vec = np.array([
        math.cos(math.radians(shoulder_angle)), 0, math.sin(math.radians(shoulder_angle))
    ])
    world[23] = -0.16 * hip_vec
    world[24] = 0.16 * hip_vec
    world[11] = -0.23 * shoulder_vec + np.array([0, -0.45, 0])
    world[12] = 0.23 * shoulder_vec + np.array([0, -0.45, 0])
    world[26] = np.array([0.12, 0.22, 0])
    knee_rad = math.radians(knee_angle)
    world[28] = world[26] + np.array([0.35 * math.sin(knee_rad), -0.38 * math.cos(knee_rad), 0])
    world[25] = np.array([-0.12, 0.22, 0])
    world[27] = np.array([-0.12, 0.60, 0])
    shoulder = world[12]
    world[14] = shoulder + np.array([0, 0.28, 0.03])
    upper = shoulder - world[14]
    upper /= np.linalg.norm(upper)
    perpendicular = np.array([1.0, 0, 0])
    perpendicular -= np.dot(perpendicular, upper) * upper
    perpendicular /= np.linalg.norm(perpendicular)
    elbow_rad = math.radians(elbow_angle)
    world[16] = world[14] + 0.25 * (
        math.cos(elbow_rad) * upper + math.sin(elbow_rad) * perpendicular
    )
    return world, centers["hand"]


def synthetic_swing_frames(fps=60, arm_early=False):
    start_frame = 100
    frames = []
    times = np.arange(-0.8, 0.501, 1.0 / fps)
    for index, value in enumerate(times):
        time_s = float(value)
        world, hand_center = synthetic_world(time_s, arm_early)
        image = np.zeros((33, 3), float)
        image[:, 0] = world[:, 0] * 220 + 320 + 100 * (time_s + 0.8)
        image[:, 1] = world[:, 1] * 220 + 240
        image[:, 2] = 0.9
        image[16, 0] += 200 * sigmoid(time_s, hand_center, 0.04)
        frames.append({
            "f": start_frame + index,
            "img": np.zeros((120, 90, 3), np.uint8),
            "pose": (image, world),
        })
    return frames, start_frame + int(round(0.8 * fps))


def test_power_chain_math():
    fps = 60
    times = np.arange(-0.8, 0.501, 1.0 / fps)
    for arm_early, expected in ((False, "sequential"), (True, "arm_early")):
        world = np.stack([synthetic_world(float(t), arm_early)[0] for t in times])
        image = np.stack([synthetic_world(float(t), arm_early)[0] for t in times])
        hand_center = -0.15 if arm_early else -0.02
        hand = np.array([
            3.0 + 16.0 * math.exp(-((float(t) - hand_center) / 0.065) ** 2)
            for t in times
        ])
        image[:, :, 2] = 0.9
        result = analyze_video.compute_power_chain(
            np.arange(len(times)), times, world, image, hand, "right", 0.9
        )
        assert result["available"] is True, result
        assert result["pattern"] == expected, result
        assert len(result["segments"]) == 5 and result["order_label"], result
        if expected == "sequential":
            assert result["status"] == "good" and result["matched"] == 4, result
            assert result["order"] == ["knee", "hip", "shoulder", "elbow", "hand"], result
        else:
            assert result["status"] == "watch" and result["arm_early"] is True, result
            assert result["order"].index("shoulder") < result["order"].index("hip"), result
    print("PASS power-chain peak timing, sequential and arm-early patterns")


def test_swing_and_coaching():
    fps = 60
    frames, contact_frame = synthetic_swing_frames(fps)
    info = analyze_video.swing_metrics(frames, fps, "right", contact_frame)
    assert info and info["power_chain"]["available"], info
    assert info["power_chain"]["pattern"] == "sequential", info["power_chain"]
    assert info["power_chain"]["order"] == ["knee", "hip", "shoulder", "elbow", "hand"]
    assert info["contact_frame"] == contact_frame

    swings = []
    for swing_id in range(1, 5):
        swings.append({
            "id": swing_id,
            "time_s": 1.0 + swing_id,
            "guess": "forehand",
            "pose_quality": 0.9,
            "contact_frame": contact_frame,
            "metrics": info["metrics"],
            "power_chain": info["power_chain"],
        })
    analysis = {
        "video": {"file": "synthetic.avi", "fps": fps, "duration_s": 8.0, "size": [1280, 720]},
        "racket_hand": "right",
        "pose_detection_rate": 0.91,
        "swings_detected": 4,
        "swings": swings,
    }
    notes = coaching.build_coaching(analysis, {
        "training_date": "2026-12-20", "stroke_hint": "forehand", "scene": "ball_machine",
        "video_name": "合成正手",
    })
    chain = notes["power_chain"]
    assert chain["available"] is True and chain["pattern"] == "sequential", chain
    assert chain["available_swings"] == 4 and chain["order_label"] == "膝 → 髋 → 肩 → 肘 → 手"
    assert "动力链时序" in notes["ai_brief"] and "峰值顺序" not in notes["ai_brief"]
    assert "膝 → 髋 → 肩 → 肘 → 手" in notes["ai_brief"]

    early_frames, early_contact = synthetic_swing_frames(fps, arm_early=True)
    early_info = analyze_video.swing_metrics(early_frames, fps, "right", early_contact)
    assert early_info["power_chain"]["pattern"] == "arm_early", early_info["power_chain"]
    early_swings = []
    for swing_id in range(1, 5):
        early_swings.append({
            "id": swing_id, "time_s": 1.0 + swing_id, "guess": "forehand", "pose_quality": 0.9,
            "metrics": early_info["metrics"], "power_chain": early_info["power_chain"],
        })
    early_notes = coaching.build_coaching({
        "video": {"file": "early.avi", "fps": fps, "duration_s": 8.0, "size": [1280, 720]},
        "racket_hand": "right", "pose_detection_rate": 0.9, "swings_detected": 4,
        "swings": early_swings,
    }, {"stroke_hint": "forehand", "scene": "ball_machine"})
    assert early_notes["power_chain"]["status"] == "watch", early_notes["power_chain"]
    assert any(issue["id"] == "power_chain" for issue in early_notes["issues"]), early_notes["issues"]

    old_analysis = json.loads(json.dumps(analysis))
    for swing in old_analysis["swings"]:
        swing.pop("power_chain", None)
    old_notes = coaching.build_coaching(old_analysis, {"stroke_hint": "forehand", "scene": "ball_machine"})
    assert old_notes["power_chain"]["available"] is False
    assert "旧版本" in old_notes["power_chain"]["reason"], old_notes["power_chain"]
    print("PASS swing_metrics integration, coaching aggregation, arm-early issue and old-record fallback")

    session_dir = ROOT / "tmp-verify70-report"
    shutil.rmtree(session_dir, ignore_errors=True)
    session_dir.mkdir()
    try:
        (session_dir / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
        payload = coach_report.generate_session(session_dir, {
            "training_date": "2026-12-20", "stroke_hint": "forehand",
            "scene": "ball_machine", "video_name": "合成正手",
        })
        assert payload["coaching"]["power_chain"]["available"] is True
        assert payload["summary"]["power_chain_order"] == "膝 → 髋 → 肩 → 肘 → 手"
        html = (session_dir / "report.html").read_text(encoding="utf-8")
        assert "动力链时序" in html and "环节顺接" in html and "下肢蹬伸" in html
        prompt = cloud_coach._prompt(payload)
        assert "动力链时序" in prompt and "峰值顺序" in prompt
    finally:
        shutil.rmtree(session_dir, ignore_errors=True)
    print("PASS report HTML and cloud AI prompt include power-chain timing")


def write_session(root, session_id, video_name="删除测试"):
    folder = root / session_id
    folder.mkdir(parents=True)
    summary = {
        "id": session_id,
        "training_date": "2026-12-20",
        "created_at": "2026-12-20T20:00:00",
        "video_name": video_name,
        "stroke": "forehand",
        "stroke_label": "正手",
        "scene": "ball_machine",
        "scene_label": "发球机",
        "racket_hand": "right",
        "racket_hand_label": "右手",
        "total_swings": 1,
        "detailed_swings": 1,
        "valid_swings": 1,
        "score": 80,
        "summary": "合成删除测试记录",
        "top_issue": "保持动作稳定",
    }
    (folder / "analysis.json").write_text(json.dumps({
        "video": {"file": "source.avi", "fps": 30, "duration_s": 1.0, "size": [64, 64]},
        "racket_hand": "right", "pose_detection_rate": 0.9, "swings_detected": 1, "swings": [],
    }), encoding="utf-8")
    (folder / "session.json").write_text(json.dumps({
        "version": "0.7.0", "summary": summary, "coaching": {"summary": "合成记录"},
        "meta": {"training_date": "2026-12-20", "scene": "ball_machine", "stroke_hint": "forehand"},
    }, ensure_ascii=False), encoding="utf-8")
    return folder


def call(base, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(base + "/api/" + path, data=data)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=8) as response:
        return json.loads(response.read().decode("utf-8"))


def test_delete_api(temp_root):
    home = temp_root / "delete-home"
    records = temp_root / "delete-records"
    cloud = temp_root / "delete-cloud" / "TennisCoach"
    new_records = temp_root / "delete-new-records"
    records.mkdir(parents=True)
    new_records.mkdir(parents=True)
    cloud.mkdir(parents=True)
    session_id = "20261220-delete01"
    folder = write_session(records, session_id)
    backup = temp_root / "delete-backup"
    shutil.copytree(folder, backup)
    (records / "notes").mkdir()
    (records / "notes" / "note.txt").write_text("keep", encoding="utf-8")

    env = dict(os.environ, TENNIS_COACH_HOME=str(home), TENNIS_COACH_NO_SHORTCUT="1")
    port = 8898
    python = BUNDLE / "python.exe"
    if not python.is_file():
        python = Path(sys.executable)
    proc = subprocess.Popen(
        [str(python), "-B", "-X", "utf8", "scripts/studio.py", "--no-browser", "--port", str(port)],
        cwd=BUNDLE, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(80):
            try:
                if call(base, "health")["version"] == "0.8.0":
                    break
            except OSError:
                time.sleep(0.15)
        else:
            raise RuntimeError("studio did not start for delete test")
        call(base, "settings", {"records_dir": str(records), "migrate": False})
        call(base, "cloud/settings", {"cloud_dir": str(cloud)})
        assert len(call(base, "sessions")["sessions"]) == 1
        for name in ("inbox", "working", "outbox", "failed"):
            target = cloud / name / session_id
            target.mkdir(parents=True)
            (target / "job.json").write_text("{}", encoding="utf-8")

        try:
            call(base, "sessions/notes/delete", {})
            raise AssertionError("non-session folder must be rejected")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
        assert (records / "notes" / "note.txt").is_file()

        result = call(base, f"sessions/{session_id}/delete", {})
        assert result["ok"] is True and result["deleted_id"] == session_id, result
        assert not folder.exists()
        for name in ("inbox", "working", "outbox", "failed"):
            assert not (cloud / name / session_id).exists(), name
        assert call(base, "sessions")["sessions"] == []
        assert call(base, "settings")["deleted_record_count"] == 1
        tombstones = json.loads((home / "deleted_records.json").read_text(encoding="utf-8"))
        assert session_id in tombstones
        try:
            call(base, f"sessions/{session_id}")
            raise AssertionError("deleted session must return 404")
        except urllib.error.HTTPError as exc:
            assert exc.code == 404

        shutil.copytree(backup, records / session_id)
        assert call(base, "sessions")["sessions"] == [], "tombstoned record must stay hidden"
        migrated = call(base, "settings", {"records_dir": str(new_records), "migrate": True})
        assert migrated["migrated"] == 0, migrated
        assert not (new_records / session_id).exists(), "migration must skip deleted records"
        assert call(base, "sessions")["sessions"] == []
        print("PASS single-session delete, cloud cleanup, tombstone and migration suppression")
    finally:
        request = home / "close-studio.request"
        try:
            request.parent.mkdir(parents=True, exist_ok=True)
            request.write_text("verify70", encoding="utf-8")
        except OSError:
            pass
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=4)
        try:
            request.unlink(missing_ok=True)
        except OSError:
            pass


def main():
    temp_root = Path(tempfile.mkdtemp(prefix="verify70-", dir=ROOT)).resolve()
    try:
        test_power_chain_math()
        test_swing_and_coaching()
        test_delete_api(temp_root)
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
    print("ALL V0.7 CHECKS PASSED")


if __name__ == "__main__":
    main()
