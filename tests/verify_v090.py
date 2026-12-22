"""Focused checks for v0.9.0: VIDEO pose mode, continuous scoring, local footwork calibration,
insights chronological sorting, single-pass GPT pack, server concurrency/cancel, and worker sync guard."""

from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "bundle"
SCRIPTS = BUNDLE / "scripts"
sys.path.insert(0, str(SCRIPTS))

import app_version
import analyze_video
import coaching
import coach_report
import footwork
import gpt_coach
import insights
import cloud_worker
import studio


def _make_pose(wrist_x=0.55, wrist_y=0.45, wrist_vis=0.95, shoulder_w=0.14):
    """Build a synthetic 33-landmark pose array with visible core joints."""
    lm = [[0.5, 0.5, 0.0, 0.1] for _ in range(33)]
    pts = {
        11: [0.5 - shoulder_w / 2, 0.35, 0.0, 0.95],
        12: [0.5 + shoulder_w / 2, 0.35, 0.0, 0.95],
        13: [0.5 - shoulder_w, 0.48, 0.0, 0.95],
        14: [0.5 + shoulder_w, 0.48, 0.0, 0.95],
        15: [0.35, 0.50, 0.0, 0.95],
        16: [wrist_x, wrist_y, 0.0, wrist_vis],
        23: [0.46, 0.56, 0.0, 0.95],
        24: [0.54, 0.56, 0.0, 0.95],
        25: [0.45, 0.72, 0.0, 0.95],
        26: [0.55, 0.72, 0.0, 0.95],
        27: [0.45, 0.88, 0.0, 0.95],
        28: [0.55, 0.88, 0.0, 0.95],
        29: [0.44, 0.90, 0.0, 0.95],
        30: [0.56, 0.90, 0.0, 0.95],
        31: [0.46, 0.91, 0.0, 0.95],
        32: [0.54, 0.91, 0.0, 0.95],
    }
    for idx, val in pts.items():
        lm[idx] = val
    return lm


def test_version_and_pose_backend():
    assert app_version.APP_VERSION == "0.9.0"
    assert studio.APP_VERSION == "0.9.0"
    assert coaching.VERSION == "0.9.0"

    if (BUNDLE / "assets" / "pose_landmarker_full.task").is_file():
        backend = analyze_video.PoseBackend(running_mode="VIDEO", delegate="cpu")
        try:
            assert backend.kind == "tasks", backend.error
            frame = np.zeros((160, 160, 3), np.uint8)
            backend.detect(frame, timestamp_ms=100)
            backend.detect(frame, timestamp_ms=100)
            backend.detect(frame, timestamp_ms=50)
        finally:
            backend.close()
    print("PASS version single-source & PoseBackend VIDEO mode")


def test_power_chain_and_keyframe_write():
    n = 25
    t = np.linspace(-0.55, 0.20, n)
    fs = []
    Wd = np.zeros((n, 33, 4), dtype=float)
    P = np.zeros((n, 33, 3), dtype=float)
    for i in range(n):
        lm = _make_pose(wrist_vis=0.05)
        lm[26][1] = 0.72 - 0.04 * np.sin(i / 4.0)
        lm[24][0] = 0.54 + 0.02 * np.cos(i / 4.0)
        lm[12][0] = 0.57 + 0.03 * np.sin(i / 3.0)
        for j in range(33):
            Wd[i, j] = lm[j]
            P[i, j] = [lm[j][0] * 100.0, lm[j][1] * 100.0, lm[j][3]]
        fs.append({"f": i, "pose": (P[i], Wd[i])})
    sp = np.zeros(n, dtype=float)
    pc = analyze_video.compute_power_chain(fs, t, Wd, P, sp, hand="right", pose_quality=0.9)
    assert isinstance(pc, dict) and "available" in pc

    with tempfile.TemporaryDirectory(prefix="v090-swing-") as tmp:
        out_dir = Path(tmp)
        dummy_img = np.full((120, 160, 3), 42, np.uint8)
        job = {
            "box": (0, 0, 160, 120),
            "sound": False,
            "frames": [{"f": i, "img": dummy_img, "pose": (P[i % n], Wd[i % n])} for i in range(40)],
        }
        rec, _ = analyze_video.write_swing(str(out_dir), 0, job, None, 30.0, "right", 160)
        assert (out_dir / rec["strip"]).is_file()
        cached_jpegs = sorted((out_dir / "swings" / "s00").glob("f*.jpg"))
        assert 1 <= len(cached_jpegs) <= 6, f"expected <=6 keyframe JPEGs, got {len(cached_jpegs)}"
    print("PASS power_chain missing-hand guard & keyframe-only write_swing")


def test_coaching_fixes_and_continuous_scoring():
    def make_analysis(stroke_hint, swings):
        return {
            "tool": "rate-my-tennis/analyze_video",
            "video": {"name": "synth.mp4", "duration_s": 10.0, "fps": 30.0},
            "handedness": {"hand": "right", "confidence": 0.9},
            "pose_detection_rate": 0.92,
            "swings_detected": len(swings),
            "swings": swings,
            "summary": {},
        }

    bh_good = [{
        "id": i, "time_s": 1.0 + i * 2.0, "pose_quality": 0.9, "guess": "backhand",
        "metrics": {
            "elbow_angle_contact": 145.0,
            "knee_min_hitting_side": 135.0,
            "hip_shoulder_separation_max": 35.0,
            "contact_side_reach": -0.78,
            "contact_body_distance": 0.80,
            "finish_height": 0.35,
            "trunk_lean_deg": 8.0,
            "backswing_to_contact_s": 0.22,
        },
    } for i in range(4)]
    c_bh = coaching.build_coaching(make_analysis("backhand", bh_good), {"stroke_hint": "backhand"})
    contact_dim = next(d for d in c_bh["dimensions"] if d["key"] == "contact")
    assert contact_dim["status"] == "good", contact_dim
    assert not any(issue.get("key") == "contact" for issue in c_bh["issues"])

    srv_swings = [{
        "id": i, "time_s": 1.0 + i * 2.0, "pose_quality": 0.9, "guess": "serve",
        "metrics": {
            "elbow_angle_contact": 160.0,
            "knee_min_hitting_side": 132.0,
            "hip_shoulder_separation_max": 40.0,
            "contact_side_reach": 0.3,
            "contact_body_distance": 0.75,
            "contact_height": 0.72,
            "finish_height": 0.4,
            "trunk_lean_deg": 25.0,
            "backswing_to_contact_s": 0.20,
        },
    } for i in range(4)]
    c_srv = coaching.build_coaching(make_analysis("serve", srv_swings), {"stroke_hint": "serve"})
    assert next(d for d in c_srv["dimensions"] if d["key"] == "finish")["status"] == "good"

    fh_lean = [dict(s, guess="forehand") for s in srv_swings]
    c_fh_lean = coaching.build_coaching(make_analysis("forehand", fh_lean), {"stroke_hint": "forehand"})
    assert next(d for d in c_fh_lean["dimensions"] if d["key"] == "finish")["status"] == "watch"

    scores = []
    for knee in (170.0, 155.0, 144.0, 128.0):
        sw = [{
            "id": i, "time_s": 1.0 + i * 2.0, "pose_quality": 0.9, "guess": "forehand",
            "metrics": {
                "elbow_angle_contact": 145.0,
                "knee_min_hitting_side": knee,
                "hip_shoulder_separation_max": 35.0,
                "shoulder_rotation_range": 65.0,
                "contact_side_reach": 0.85,
                "contact_body_distance": 0.85,
                "finish_height": 0.35,
                "trunk_lean_deg": 8.0,
                "head_movement": 0.08,
                "backswing_to_contact_s": 0.22,
            },
        } for i in range(4)]
        res = coaching.build_coaching(make_analysis("forehand", sw), {"stroke_hint": "forehand"})
        scores.append(res["score"])
        assert all(isinstance(d.get("subscore"), (int, float)) for d in res["dimensions"]), res["dimensions"]
    assert scores[0] < scores[1] < scores[2] < scores[3], f"non-monotonic scores: {scores}"
    print("PASS coaching backhand contact, serve trunk lean, continuous monotonic scoring")


def test_footwork_and_insights():
    corners = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
    still_samples = []
    for i in range(40):
        jx = 0.0015 if i % 2 == 0 else -0.0015
        pose = [[0.5, 0.5, 0.0] for _ in range(33)]
        for idx in (27, 29, 31):
            pose[idx] = [0.48 + jx, 0.80, 0.95]
        for idx in (28, 30, 32):
            pose[idx] = [0.52 + jx, 0.80, 0.95]
        still_samples.append({"t": round(i * 0.1, 2), "pose": pose})
    fw_still = footwork.analyze_tracking({"samples": still_samples}, corners, swings=[{"id": 0, "time_s": 1.0}])
    assert fw_still["available"] is False, f"pure stationary jitter should not form moving trail: {fw_still}"

    mixed_samples = []
    for i in range(40):
        t_s = round(i * 0.1, 2)
        if i <= 10:
            x = 0.30 + 0.20 * (i / 10.0)
        else:
            x = 0.50 + (0.0015 if i % 2 == 0 else -0.0015)
        pose = [[0.5, 0.5, 0.0] for _ in range(33)]
        for idx in (27, 29, 31):
            pose[idx] = [x - 0.02, 0.80, 0.95]
        for idx in (28, 30, 32):
            pose[idx] = [x + 0.02, 0.80, 0.95]
        mixed_samples.append({"t": t_s, "pose": pose})
    fw_mixed = footwork.analyze_tracking({"samples": mixed_samples}, corners, swings=[{"id": 0, "time_s": 2.0}])
    assert fw_mixed["available"] is True and 1.5 <= fw_mixed["distance_m"] <= 2.6, fw_mixed
    assert fw_mixed["center_return_time_s"] is None

    with tempfile.TemporaryDirectory(prefix="v090-insights-") as tmp:
        rec = Path(tmp)
        for sid, day, created, t_base, spd in [
            ("20261201-090000-aaaaaa", "2026-12-01", "2026-12-01T09:00:00", 10.0, 50.0),
            ("20261210-090000-bbbbbb", "2026-12-10", "2026-12-10T09:00:00", 1.0, 80.0),
        ]:
            d = rec / sid
            d.mkdir()
            swings = [
                {"id": 0, "time_s": 1.0, "pose_quality": 0.9, "guess": "forehand",
                 "metrics": {"elbow_angle_contact": 140, "knee_min_hitting_side": 135, "hip_shoulder_separation_max": 32, "finish_height": 0.35}},
                {"id": 1, "time_s": 3.0, "pose_quality": 0.9, "guess": "forehand",
                 "metrics": {"elbow_angle_contact": 141, "knee_min_hitting_side": 136, "hip_shoulder_separation_max": 33, "finish_height": 0.36}},
                {"id": 2, "time_s": 5.0, "pose_quality": 0.9, "guess": "forehand",
                 "metrics": {"elbow_angle_contact": 139, "knee_min_hitting_side": 134, "hip_shoulder_separation_max": 31, "finish_height": 0.34}},
                {"id": 3, "time_s": 7.0, "pose_quality": 0.9, "guess": "backhand",
                 "metrics": {"elbow_angle_contact": 175, "knee_min_hitting_side": 170, "hip_shoulder_separation_max": 5, "finish_height": -0.2}},
            ]
            (d / "analysis.json").write_text(json.dumps({
                "tool": "rate-my-tennis/analyze_video",
                "video": {"name": f"{sid}.mp4", "duration_s": 20.0, "fps": 30.0},
                "handedness": {"hand": "right", "confidence": 0.9},
                "pose_detection_rate": 0.95,
                "swings_detected": len(swings),
                "swings": swings,
                "summary": {},
            }), encoding="utf-8")
            (d / "session_meta.json").write_text(json.dumps({
                "id": sid, "training_date": day, "created_at": created,
                "stroke_hint": "random", "scene": "court",
            }), encoding="utf-8")
            (d / "court.json").write_text(json.dumps([
                {"kind": "return", "t0": t_base - 0.5, "t1": t_base + k, "speed": spd, "zone": 1, "target": 1, "hit": True, "corners": corners}
                for k in range(3)
            ]), encoding="utf-8")
            coach_report.generate_session(d)

        records_in = []
        for sid in sorted(os.listdir(rec)):
            d = rec / sid
            payload = json.loads((d / "session.json").read_text(encoding="utf-8"))
            row = studio.archive_info(dict(payload.get("summary") or payload), d)
            shots = json.loads((d / "court.json").read_text(encoding="utf-8"))
            records_in.append({"summary": row, "coaching": payload.get("coaching") or {}, "shots": shots})
        out = insights.build(records_in)
        assert out["shots"]["return"]["speed_change"] == 30.0, out["shots"]["return"]
        assert out["latest"]["consistency"]["score"] >= 92, out["latest"]["consistency"]
    print("PASS footwork anti-jitter & recovery + insights chronological speed_change & per-stroke consistency")


def test_gpt_coach_and_worker_and_studio():
    swings = [
        {"id": i, "time_s": 1.0 + i * 2.5, "pose_quality": 0.9, "guess": "forehand",
         "issues": [], "arm_early": False, "sequential": True, "goodness": 6.0, "metrics": {}}
        for i in range(20)
    ]
    selected = gpt_coach.select_swings(swings, max_clips=8)
    ids = [s["id"] for s in selected]
    assert max(ids) >= 15, f"uniform fill failed to cover late swings: {ids}"

    parsed = gpt_coach._extract_json('前导说明 {"overall_score": 81, "summary": "ok"} 尾注 {不是json}')
    assert parsed["overall_score"] == 81
    assert gpt_coach._normalize_timestamps(["01:02.5", "00:14", 3.25]) == [62.5, 14.0, 3.25]

    with tempfile.TemporaryDirectory(prefix="v090-worker-") as tmp:
        cloud_root = Path(tmp)
        pending = cloud_root / "inbox" / "job001"
        pending.mkdir(parents=True)
        (pending / "source.mp4").write_bytes(b"12345")
        (pending / "job.json").write_text(json.dumps({
            "job_id": "job001", "video_file": "source.mp4", "video_size": 999999,
        }), encoding="utf-8")
        assert cloud_worker.claim_next(cloud_root) is None
        (pending / "job.json").write_text(json.dumps({
            "job_id": "job001", "video_file": "source.mp4", "video_size": 5,
        }), encoding="utf-8")
        claimed = cloud_worker.claim_next(cloud_root)
        assert claimed is not None and claimed.name == "job001"

    with tempfile.TemporaryDirectory(prefix="v090-studio-") as tmp:
        home = Path(tmp) / "home"
        records = home / "Results"
        sid = "20261222-100000-abc123"
        sdir = records / sid
        sdir.mkdir(parents=True)
        video_path = sdir / "source.mp4"
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(video_path), fourcc, 15.0, (320, 240))
        for f in range(60):
            img = np.full((240, 320, 3), (30, 70, 40), np.uint8)
            cv2.circle(img, (60 + f * 3, 120), 10, (80, 240, 220), -1)
            writer.write(img)
        writer.release()
        cv2.imwrite(str(sdir / "strip_s00.jpg"), np.full((120, 480, 3), 60, np.uint8))

        samples = []
        for i in range(40):
            pose = [[0.5, 0.5, 0.0] for _ in range(33)]
            x_shift = 0.25 + 0.5 * (i / 39.0)
            for idx in (27, 29, 31):
                pose[idx] = [x_shift - 0.02, 0.80, 0.95]
            for idx in (28, 30, 32):
                pose[idx] = [x_shift + 0.02, 0.80, 0.95]
            samples.append({"t": round(i * 0.1, 2), "pose": pose})
        (sdir / "tracking.json").write_text(json.dumps({"fps": 15.0, "samples": samples}), encoding="utf-8")
        (sdir / "analysis.json").write_text(json.dumps({
            "tool": "rate-my-tennis/analyze_video",
            "video": {"name": "synth_single.mp4", "duration_s": 4.0, "fps": 15.0},
            "handedness": {"hand": "right", "confidence": 0.9},
            "pose_detection_rate": 0.95,
            "swings_detected": 1,
            "swings": [{
                "id": 0, "time_s": 1.8, "pose_quality": 0.9, "guess": "forehand", "strip": "strip_s00.jpg",
                "metrics": {"elbow_angle_contact": 145.0, "knee_min_hitting_side": 135.0, "hip_shoulder_separation_max": 35.0, "contact_body_distance": 0.82, "finish_height": 0.35, "trunk_lean_deg": 8.0, "backswing_to_contact_s": 0.22},
            }],
            "summary": {},
        }), encoding="utf-8")
        (sdir / "session_meta.json").write_text(json.dumps({
            "id": sid, "training_date": "2026-12-22", "created_at": "2026-12-22T10:00:00",
            "stroke_hint": "forehand", "scene": "ball_machine",
        }), encoding="utf-8")
        coach_report.generate_session(sdir)

        port = 8894
        env = dict(os.environ, TENNIS_COACH_HOME=str(home), TENNIS_COACH_NO_SHORTCUT="1")
        proc = subprocess.Popen(
            [sys.executable, "-B", "-X", "utf8", str(SCRIPTS / "studio.py"), "--no-browser", "--port", str(port)],
            cwd=str(BUNDLE), env=env,
        )
        try:
            for _ in range(40):
                try:
                    with urllib.request.urlopen(f"http://localhost:{port}/api/health", timeout=2) as resp:
                        health = json.load(resp)
                    assert health["version"] == "0.9.0" and health.get("app_dir")
                    break
                except OSError:
                    time.sleep(0.15)
            else:
                raise AssertionError("studio failed to start on localhost")

            with urllib.request.urlopen(f"http://localhost:{port}/js/state.js", timeout=3) as resp:
                assert resp.status == 200 and "export const state" in resp.read().decode("utf-8")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/sessions", timeout=3) as resp:
                sess = json.load(resp)["sessions"][0]
            assert sess["thumbnail"] is True and sess["thumbnail_file"] == "strip_s00.jpg", sess

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/sessions/{sid}/calibrate",
                data=json.dumps({"corners": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]}).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                cal = json.load(resp)
            assert cal["ok"] and cal["footwork"]["available"] and cal["footwork"]["distance_m"] > 1.0, cal
            assert (sdir / "court_calibration.json").is_file() and (sdir / "footwork.json").is_file()

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/sessions/{sid}/ai-coach/pack",
                data=json.dumps({"max_clips": 4, "async": True}).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                job = json.load(resp)
            for _ in range(60):
                if job.get("status") != "running":
                    break
                time.sleep(0.2)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/sessions/{sid}/gpt_pack", timeout=5) as resp:
                    job = json.load(resp)
            assert job["status"] == "done" and job["pack"]["clip_count"] == 1, job
            manifest = json.loads((sdir / "gpt_pack" / "manifest.json").read_text(encoding="utf-8"))
            assert "compiled_start_s" in manifest["clips"][0] and "slow_start_s" in manifest["clips"][0]
            metrics_json = json.loads((sdir / "gpt_pack" / "analysis_data.json").read_text(encoding="utf-8"))
            assert "raw_frames" not in metrics_json["selected_swings"][0]

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/jobs/{sid}/cancel",
                data=b"{}",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                cancelled = json.load(resp)
            assert cancelled["ok"] and cancelled["status"] in ("idle", "cancelled"), cancelled
        finally:
            proc.terminate()
            proc.wait(timeout=10)
    print("PASS gpt_coach single-pass/uniform-fill + cloud_worker sync guard + studio localhost/calibrate/async-pack/cancel")


if __name__ == "__main__":
    test_version_and_pose_backend()
    test_power_chain_and_keyframe_write()
    test_coaching_fixes_and_continuous_scoring()
    test_footwork_and_insights()
    test_gpt_coach_and_worker_and_studio()
    print("ALL v0.9.0 BACKEND CHECKS PASSED")
