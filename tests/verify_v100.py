"""Focused checks for v1.0.0: streaming detail_pass, multi-person lock-on, rear-cam L/R guard,
serve Trophy Pose, HW transcode fallback, QR code decode, LAN mobile upload isolation,
court presets, zero-copy local pick, disk precheck, reanalyze keeping calibration, and archive-video."""

from pathlib import Path
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "bundle"
SCRIPTS = BUNDLE / "scripts"
sys.path.insert(0, str(SCRIPTS))

import analyze_video
import app_version
import coach_report
import coaching
import footwork
import lan_upload
import playback
import studio


def _make_pose(cx, cy, torso=120.0, mirror_lr=False):
    lm = np.zeros((33, 3), dtype=np.float32)
    lm[:, 2] = 0.95
    half_sh = torso * 0.28
    half_hip = torso * 0.22
    l_sign = 1.0 if mirror_lr else -1.0
    r_sign = -l_sign
    sh_y = cy - torso
    lm[0, :2] = [cx, sh_y - 30.0]
    lm[11, :2] = [cx + l_sign * half_sh, sh_y]
    lm[12, :2] = [cx + r_sign * half_sh, sh_y]
    lm[13, :2] = [cx + l_sign * (half_sh + 25), sh_y + 30]
    lm[14, :2] = [cx + r_sign * (half_sh + 25), sh_y + 30]
    lm[15, :2] = [cx + l_sign * (half_sh + 45), sh_y + 60]
    lm[16, :2] = [cx + r_sign * (half_sh + 45), sh_y + 60]
    lm[23, :2] = [cx + l_sign * half_hip, cy]
    lm[24, :2] = [cx + r_sign * half_hip, cy]
    lm[25, :2] = [cx + l_sign * half_hip, cy + torso * 0.7]
    lm[26, :2] = [cx + r_sign * half_hip, cy + torso * 0.7]
    lm[27, :2] = [cx + l_sign * half_hip, cy + torso * 1.4]
    lm[28, :2] = [cx + r_sign * half_hip, cy + torso * 1.4]
    wd = np.zeros((33, 3), dtype=np.float32)
    wd[:, 0] = (lm[:, 0] - cx) / torso * 0.5
    wd[:, 1] = (lm[:, 1] - cy) / torso * 0.5
    return lm, wd


def _make_synthetic_video(path, frames=75, fps=30.0, size=(320, 240)):
    fourcc = cv2.VideoWriter_fourcc(*"MJPG")
    writer = cv2.VideoWriter(str(path), fourcc, fps, size)
    assert writer.isOpened()
    for i in range(frames):
        frame = np.full((size[1], size[0], 3), (24, 52, 34), dtype=np.uint8)
        cx = int(60 + (i * 3) % 200)
        cv2.circle(frame, (cx, 120), 18, (80, 240, 200), -1)
        writer.write(frame)
    writer.release()


def test_version_and_multi_pose_lock():
    assert app_version.APP_VERSION == "1.0.0"
    assert studio.APP_VERSION == "1.0.0"
    assert coaching.VERSION == "1.0.0"

    if (BUNDLE / "assets" / "pose_landmarker_full.task").is_file():
        b = analyze_video.PoseBackend(running_mode="video", delegate="cpu", num_poses=3)
        try:
            assert b.kind == "tasks" and b.num_poses == 3
            assert len(analyze_video._MODEL_BYTES_CACHE) >= 1
            assert isinstance(b.detect_all(np.zeros((160, 160, 3), np.uint8), timestamp_ms=0), list)
        finally:
            b.close()

    tracker = analyze_video._PoseLockTracker()
    target0 = _make_pose(220.0, 260.0, torso=120.0)
    bystander = _make_pose(540.0, 250.0, torso=130.0)
    assert tracker.select([target0], 640, 480) is target0

    target1 = _make_pose(232.0, 258.0, torso=118.0)
    assert tracker.select([bystander, target1], 640, 480) is target1

    far_bystander = _make_pose(820.0, 250.0, torso=65.0)
    assert tracker.select([far_bystander], 640, 480) is None


def test_lr_stabilizer_and_serve_trophy_pose():
    seq = [_make_pose(300.0, 260.0, 120.0, mirror_lr=(k == 2)) for k in range(5)]
    P = np.stack([item[0] for item in seq])
    Wd = np.stack([item[1] for item in seq])
    P_fix, _ = analyze_video._stabilize_lr_sequence(P, Wd)
    assert P_fix[2, 11, 0] < P_fix[2, 12, 0]

    fps = 30.0
    frames = []
    for k in range(40):
        t = (k - 24) / fps
        lm, wd = _make_pose(300.0, 300.0, torso=120.0)
        toss_y = 300.0 - 120.0 * (1.45 if -0.55 <= t <= -0.20 else 0.7)
        lm[15, :2] = [250.0, toss_y]
        phase = math.exp(-((t / 0.08) ** 2))
        lm[16, :2] = [345.0 + 90.0 * math.sin(t * 4.0), 300.0 - 120.0 * (0.6 + 1.15 * phase)]
        wd[16] = [(lm[16, 0] - 300.0) / 120.0 * 0.5, (lm[16, 1] - 300.0) / 120.0 * 0.5, 0.25 * math.sin(t * 3.0)]
        frames.append({"f": k, "img": np.zeros((10, 10, 3), np.uint8), "pose": (lm, wd)})
    info = analyze_video.swing_metrics(frames, fps, "right", contact_f=24)
    assert info is not None
    assert info["metrics"]["trophy_prep_height"] is not None and info["metrics"]["trophy_prep_height"] > 1.2
    analysis = {
        "video": {"file": "serve.mp4", "fps": 30.0, "duration_s": 5.0},
        "racket_hand": "right",
        "pose_detection_rate": 0.92,
        "swings_detected": 2,
        "swings": [
            {"id": 0, "time_s": 1.0, "guess": "serve", "pose_quality": 0.9, "metrics": dict(info["metrics"])},
            {
                "id": 1, "time_s": 3.0, "guess": "serve", "pose_quality": 0.9,
                "metrics": {**info["metrics"], "contact_height": round(info["metrics"]["contact_height"] - 0.12, 2)},
            },
        ],
    }
    report = coaching.build_coaching(analysis, {"stroke_hint": "serve", "scene": "court"})
    contact_dim = next(d for d in report["dimensions"] if d["key"] == "contact")
    assert "奖杯姿势" in contact_dim["evidence"] and "击球高度波动" in contact_dim["evidence"]


def test_streaming_detail_pass_frees_frames():
    with tempfile.TemporaryDirectory() as td:
        vid = Path(td) / "clip.avi"
        _make_synthetic_video(vid, frames=180, fps=30.0)
        args = type("Args", (), {"pre": 0.4, "post": 0.3, "crop_size": 240, "roi": None, "delegate": "cpu"})()
        dummy_backend = type("B", (), {"kind": None})()
        swings = [{"f": 30, "speed": 10.0, "sound": False}, {"f": 145, "speed": 10.0, "sound": False}]
        recs = [{"f": f, "pose": None, "motion": 0.0} for f in range(0, 180, 2)]
        seen = []

        def on_done(sid, job):
            seen.append((sid, len(job["frames"])))

        jobs = analyze_video.detail_pass(
            str(vid), dummy_backend, args, 30.0, swings, [0, 1], recs, 2, (320, 240), td, on_swing_done=on_done
        )
        assert [s[0] for s in seen] == [0, 1] and all(cnt >= 10 for _, cnt in seen)
        assert all(len(jobs[sid]["frames"]) == 0 for sid in (0, 1))


def test_hw_playback_and_fallback():
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "source.avi"
        _make_synthetic_video(src, frames=45, fps=30.0)
        playback._HW_ENCODER_CACHE = None
        playback.convert(src, lambda p: None)
        out = src.parent / "playback.mp4"
        assert out.is_file() and playback.duration(out) > 0.8

        os.environ["TENNIS_COACH_DISABLE_HW_ENCODE"] = "1"
        try:
            playback._HW_ENCODER_CACHE = None
            out.unlink()
            playback.convert(src, lambda p: None)
            assert out.is_file() and playback.duration(out) > 0.8
        finally:
            os.environ.pop("TENNIS_COACH_DISABLE_HW_ENCODE", None)
            playback._HW_ENCODER_CACHE = None


def test_qr_decode_and_lan_upload_isolation():
    url = "http://192.168.1.88:54321/m?pin=482910"
    mat = lan_upload.encode_qr_matrix(url)
    svg = lan_upload.render_qr_svg(url)
    assert "<svg" in svg and "</svg>" in svg
    n = len(mat)
    border = 4
    scale = 10
    img = np.full(((n + 2 * border) * scale, (n + 2 * border) * scale), 255, dtype=np.uint8)
    for r, row in enumerate(mat):
        for c, cell in enumerate(row):
            if cell:
                y0 = (r + border) * scale
                x0 = (c + border) * scale
                img[y0:y0 + scale, x0:x0 + scale] = 0
    decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
    assert decoded == url, f"QR decode mismatch: got {decoded!r}"

    with tempfile.TemporaryDirectory() as td:
        inbox = Path(td) / ".inbox"
        vid = Path(td) / "phone_clip.avi"
        _make_synthetic_video(vid, frames=30, fps=30.0)
        raw_bytes = vid.read_bytes()

        def fake_create_draft(name, src_path):
            did = "a" * 32
            dst = inbox / did / f"source{Path(name).suffix.lower()}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src_path, dst)
            return {"id": did, "name": name, "source_file": dst.name, "size": dst.stat().st_size, "duration_s": 1.0}

        mgr = lan_upload.LanUploadManager(lambda: inbox, fake_create_draft)
        st = mgr.start(bind_host="127.0.0.1")
        try:
            assert st["active"] and len(st["pin"]) == 6 and st["pin"].isdigit()
            port = int(st["url"].split(":")[2].split("/")[0])
            lan_base = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(f"{lan_base}/m", timeout=5) as r:
                assert r.status == 200 and "手机传片到电脑" in r.read().decode("utf-8")
            try:
                urllib.request.urlopen(f"{lan_base}/api/sessions", timeout=5)
                raise AssertionError("LAN server exposed /api/sessions")
            except urllib.error.HTTPError as e:
                assert e.code == 404
            bad_req = urllib.request.Request(
                f"{lan_base}/api/lan/upload?pin=000000&name=phone_clip.avi",
                data=raw_bytes, method="POST",
            )
            try:
                urllib.request.urlopen(bad_req, timeout=5)
                raise AssertionError("wrong PIN accepted")
            except urllib.error.HTTPError as e:
                assert e.code == 403
            ok_req = urllib.request.Request(
                f"{lan_base}/api/lan/upload?pin={st['pin']}&name=phone_clip.avi&scene=court&stroke=forehand",
                data=raw_bytes, method="POST",
            )
            with urllib.request.urlopen(ok_req, timeout=10) as r:
                assert json.loads(r.read().decode("utf-8"))["ok"] is True
            items = mgr.consume_received()
            assert len(items) == 1 and items[0]["scene"] == "court"
        finally:
            assert not mgr.stop()["active"]


def test_studio_v100_endpoints():
    try:
        studio._check_disk_space(ROOT, 10 ** 16)
        raise AssertionError("disk space check did not trigger")
    except ValueError as exc:
        assert "剩余空间不足" in str(exc)

    with tempfile.TemporaryDirectory(prefix="verify100-") as td:
        home = Path(td) / "home"
        records = home / "Results"
        sid = "20261224-100000-v100aa"
        sdir = records / sid
        sdir.mkdir(parents=True)
        src = sdir / "source.avi"
        _make_synthetic_video(src, frames=60, fps=30.0)
        corners = [[0.15, 0.2], [0.85, 0.2], [0.92, 0.88], [0.08, 0.88]]
        (sdir / footwork.CALIBRATION_FILE).write_text(json.dumps({"corners": corners}), encoding="utf-8")
        (sdir / "court.json").write_text(
            json.dumps([{"kind": "feed", "t0": 0.1, "t1": 0.9, "zone": 1, "target": 1, "hit": True, "speed": 52.0, "corners": corners}]),
            encoding="utf-8",
        )
        (sdir / "analysis.json").write_text(json.dumps({
            "video": {"file": "source.avi", "fps": 30.0, "duration_s": 2.0, "size": [320, 240]},
            "racket_hand": "right", "pose_detection_rate": 0.8, "swings_detected": 0, "swings": [],
        }), encoding="utf-8")
        (sdir / "session_meta.json").write_text(json.dumps({
            "training_date": "2026-12-24", "video_name": "source.avi", "source_file": "source.avi",
            "scene": "court", "stroke_hint": "forehand", "hand": "right",
        }), encoding="utf-8")
        cv2.imwrite(str(sdir / "strip_s00.jpg"), np.zeros((100, 200, 3), np.uint8))
        coach_report.generate_session(sdir)

        old_home, old_cfg, old_def = studio.DATA_HOME, studio.CONFIG_PATH, studio.DEFAULT_RECORDS_DIR
        try:
            studio.DATA_HOME, studio.CONFIG_PATH, studio.DEFAULT_RECORDS_DIR = home, home / "config.json", records
            draft = studio._import_local_video_to_draft(src)
            assert draft["id"] and draft["size"] > 0
        finally:
            studio.DATA_HOME, studio.CONFIG_PATH, studio.DEFAULT_RECORDS_DIR = old_home, old_cfg, old_def

        port = 8906
        env = dict(os.environ, TENNIS_COACH_HOME=str(home), TENNIS_COACH_NO_SHORTCUT="1")
        proc = subprocess.Popen(
            [sys.executable, "-B", "-X", "utf8", str(SCRIPTS / "studio.py"), "--no-browser", "--port", str(port)],
            cwd=str(BUNDLE), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        base = f"http://127.0.0.1:{port}"

        def api(path, body=None):
            data = json.dumps(body).encode("utf-8") if body is not None else None
            req = urllib.request.Request(
                f"{base}/api/{path}", data=data,
                headers={"Content-Type": "application/json"} if data is not None else {},
            )
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode("utf-8"))

        try:
            for _ in range(80):
                try:
                    if api("health")["version"] == "1.0.0":
                        break
                except OSError:
                    time.sleep(0.15)
            else:
                raise RuntimeError("studio failed to start")

            saved = api("court-presets", {"name": "固定底线机位", "corners": corners, "scene": "court"})
            assert saved["ok"] and len(saved["presets"]) == 1
            deleted = api("court-presets/delete", {"id": saved["preset"]["id"]})
            assert deleted["ok"] and len(deleted["presets"]) == 0

            lan = api("lan/start", {})
            assert lan["active"] and "<svg" in lan["qr_svg"] and len(lan["pin"]) == 6
            assert not api("lan/stop", {})["active"]

            if (BUNDLE / "assets" / "pose_landmarker_full.task").is_file():
                re_res = api(f"sessions/{sid}/reanalyze", {"max_swings": 8, "stroke_hint": "forehand", "hand": "right"})
                assert re_res["ok"]
                for _ in range(180):
                    st = api(f"jobs/{sid}")
                    if st["status"] in ("done", "error", "cancelled"):
                        break
                    time.sleep(0.25)
                assert st["status"] == "done", st
                assert (sdir / footwork.CALIBRATION_FILE).is_file()
                assert len(json.loads((sdir / "court.json").read_text(encoding="utf-8"))) == 1

            cv2.imwrite(str(sdir / "strip_s00.jpg"), np.zeros((100, 200, 3), np.uint8))
            arch = api(f"sessions/{sid}/archive-video", {})
            assert arch["ok"] and arch["freed_bytes"] > 0 and not src.exists()
            assert (sdir / "analysis.json").is_file() and (sdir / "strip_s00.jpg").is_file()
            assert api(f"sessions/{sid}")["summary"]["source_archived"] is True
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    test_version_and_multi_pose_lock()
    test_lr_stabilizer_and_serve_trophy_pose()
    test_streaming_detail_pass_frees_frames()
    test_hw_playback_and_fallback()
    test_qr_decode_and_lan_upload_isolation()
    test_studio_v100_endpoints()
    print("PASS v1.0.0 repo tests")
