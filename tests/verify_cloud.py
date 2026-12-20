"""Focused checks for v0.6.0: footwork estimates, cloud queue, worker, AI coach."""

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bundle" / "scripts"))

from PIL import Image
import cv2
import numpy as np

import cloud_coach
import cloud_queue
import cloud_worker
import footwork


BUNDLE = ROOT / "bundle"
CORNERS = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]


def pose_at(x, y=0.87, visibility=0.9):
    pose = [[0.0, 0.0, 0.0] for _ in range(33)]
    pose[27] = [x, y, visibility]
    pose[28] = [x + 0.008, y, visibility]
    return pose


def synthetic_tracking():
    samples = []
    for index in range(90):
        time_s = index / 30.0
        if time_s < 1.0:
            x = 0.32 + 0.25 * time_s
        elif time_s < 2.0:
            x = 0.57 - 0.25 * (time_s - 1.0)
        else:
            x = 0.32 + 0.15 * (time_s - 2.0)
        samples.append({"f": index, "t": round(time_s, 4), "pose": pose_at(x)})
    return {"version": 1, "fps": 30.0, "frame_size": [1280, 720], "roi": None, "samples": samples}


def test_footwork(temp_root):
    tracking = synthetic_tracking()
    result = footwork.analyze_tracking(tracking, CORNERS, [{"id": 1, "time_s": 0.0}])
    assert result["available"] is True, result
    assert result["valid_samples"] == 90 and result["coverage"] == 1.0, result
    assert result["distance_m"] > 4.0, result
    assert result["moving_time_s"] > 2.0 and result["average_speed_kmh"] > 1.0, result
    assert result["peak_speed_kmh"] > result["average_speed_kmh"] > 0, result
    assert result["center_return_time_s"] is not None
    assert 0.05 <= result["center_return_time_s"] <= 0.5, result["center_return_time_s"]
    assert len(result["heatmap"]) == 4 and all(len(row) == 3 for row in result["heatmap"])
    assert 95 <= sum(sum(row) for row in result["heatmap"]) <= 105, result["heatmap"]
    assert sum(result["lateral_share"].values()) == 100, result["lateral_share"]
    assert sum(result["depth_share"].values()) == 100, result["depth_share"]
    assert result["lateral_share"]["right"] == 0 or result["lateral_share"]["center"] > 0
    assert result["depth_share"]["back"] == 100, result["depth_share"]
    assert result["near_side"] == "near"

    no_ankles = {"version": 1, "samples": [{"t": i / 30, "pose": pose_at(0.5, visibility=0.1)} for i in range(10)]}
    missing = footwork.analyze_tracking(no_ankles, CORNERS)
    assert missing["available"] is False and "脚踝" in missing["reason"], missing
    sparse = footwork.analyze_tracking({"samples": []}, CORNERS)
    assert sparse["available"] is False, sparse
    jumped = footwork.analyze_tracking({
        "samples": [
            {"t": 0.0, "pose": pose_at(0.2)},
            {"t": 0.1, "pose": pose_at(0.8)},
            {"t": 0.2, "pose": pose_at(0.2)},
            {"t": 0.3, "pose": pose_at(0.8)},
            {"t": 0.4, "pose": pose_at(0.2)},
        ],
    }, CORNERS)
    assert jumped["available"] is False, jumped
    try:
        footwork.analyze_tracking(tracking, [[0.1, 0.1], [0.1, 0.1], [0.1, 0.1], [0.1, 0.1]])
        raise AssertionError("invalid corners must be rejected")
    except ValueError:
        pass

    session_dir = temp_root / "footwork-session"
    session_dir.mkdir()
    (session_dir / "tracking.json").write_text(json.dumps(tracking), encoding="utf-8")
    no_court = footwork.analyze_session(session_dir)
    assert no_court["available"] is False and "标定" in no_court["reason"], no_court
    (session_dir / "court.json").write_text(json.dumps([{"corners": CORNERS, "kind": "feed"}]), encoding="utf-8")
    (session_dir / "analysis.json").write_text(json.dumps({"swings": [{"time_s": 0.0}]}), encoding="utf-8")
    session_result = footwork.analyze_session(session_dir)
    assert session_result["available"] is True and session_result["court_corners"] == CORNERS, session_result
    (session_dir / "court.json").write_text(json.dumps([{"corners": [[0.1, 0.1]] * 4}]), encoding="utf-8")
    bad_court = footwork.analyze_session(session_dir)
    assert bad_court["available"] is False and "场角" in bad_court["reason"], bad_court
    print("PASS footwork projection, recovery time, heatmap and unavailable reasons")


def make_minimal_analysis():
    return {
        "tool": "rate-my-tennis/analyze_video",
        "version": 1,
        "mode": "pose",
        "video": {"file": "source.avi", "fps": 30.0, "duration_s": 3.0, "size": [1280, 720]},
        "racket_hand": "right",
        "racket_hand_source": "auto-detected",
        "racket_hand_confidence": "given",
        "pose_detection_rate": 0.9,
        "swings_detected": 0,
        "contact_timing": "hand speed",
        "all_swing_times_s": [],
        "median_gap_between_swings_s": None,
        "swings": [],
        "aggregate_by_guess": {},
        "notes": [],
    }


def make_bundle_fixture(temp_root):
    """The public repo does not ship the binary pose model, so use a placeholder."""
    fixture = temp_root / "bundle-fixture"
    shutil.copytree(BUNDLE / "scripts", fixture / "scripts")
    shutil.copy2(BUNDLE / "requirements-cloud.txt", fixture / "requirements-cloud.txt")
    assets = fixture / "assets"
    assets.mkdir()
    (assets / "pose_landmarker_full.task").write_bytes(b"placeholder-model" * 70000)
    return fixture


def make_session(root, session_id="20261220-cloudtest01"):
    session_dir = root / session_id
    session_dir.mkdir(parents=True)
    source = session_dir / "source.avi"
    writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (64, 64))
    assert writer.isOpened(), "cannot create synthetic test AVI"
    for _ in range(3):
        writer.write(np.zeros((64, 64, 3), np.uint8))
    writer.release()
    (session_dir / "session_meta.json").write_text(json.dumps({
        "training_date": "2026-12-18", "video_name": "发球机 测试.avi", "stroke_hint": "backhand",
        "hand": "right", "roi": [0.0, 0.0, 1.0, 1.0], "start": 0.0, "end": 0.0, "max_swings": 6,
    }, ensure_ascii=False), encoding="utf-8")
    (session_dir / "session.json").write_text(json.dumps({
        "summary": {"id": session_id, "training_date": "2026-12-18", "video_name": "发球机 测试.avi", "stroke": "backhand"},
    }, ensure_ascii=False), encoding="utf-8")
    (session_dir / "court.json").write_text(json.dumps([{"corners": CORNERS, "kind": "feed"}]), encoding="utf-8")
    return session_dir


def make_ai_server():
    captured = {"requests": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            captured["requests"].append({"path": self.path, "headers": dict(self.headers), "body": body})
            if len(captured["requests"]) == 2:
                content = "这不是 JSON"
            else:
                content = "```json\n" + json.dumps({
                    "summary": "转体充分，但击球前屈膝还可以更稳定。",
                    "strengths": ["转体引拍清晰", "随挥完整"],
                    "priorities": [{
                        "title": "击球前蓄力不足", "evidence": "触球前膝关节角度偏大",
                        "why": "下肢没有充分加载", "drill": "做 3 组 10 次分腿垫步后停住蓄力",
                        "cue": "先坐胯再挥拍",
                    }],
                    "training_plan": [{"title": "影子挥拍", "detail": "慢速完成引拍和蓄力", "dose": "3 组 × 10 次"}],
                    "checkpoints": ["屈膝角度是否降低", "击球点是否在身体前侧"],
                    "confidence": "medium",
                }, ensure_ascii=False) + "\n```"
            payload = {"choices": [{"message": {"content": content}}]}
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, captured


def test_cloud_coach(temp_root):
    session_dir = temp_root / "ai-session"
    session_dir.mkdir()
    Image.new("RGB", (64, 48), (80, 180, 110)).save(session_dir / "overview.jpg", "JPEG")
    (session_dir / "session.json").write_text(json.dumps({
        "summary": {
            "video_name": "正手测试", "stroke_label": "正手", "racket_hand_label": "右手",
            "total_swings": 4, "detailed_swings": 4, "valid_swings": 3, "pose_detection_rate": 0.85, "score": 78,
        },
        "coaching": {
            "summary": "规则摘要", "dimensions": [{"label": "蓄力屈膝", "status": "watch", "evidence": "偏直", "target": "屈膝"}],
            "issues": [{"title": "屈膝不足", "evidence": "触球前膝角偏大", "drill": "分腿垫步"}],
        },
    }, ensure_ascii=False), encoding="utf-8")
    (session_dir / "footwork.json").write_text(json.dumps({
        "available": True, "distance_m": 120.3, "average_speed_kmh": 6.4, "peak_speed_kmh": 12.8, "center_return_time_s": 1.2,
    }), encoding="utf-8")

    missing = cloud_coach.generate(session_dir)
    assert missing["available"] is False and "未配置" in missing["reason"], missing
    assert cloud_coach._endpoint("https://example.test") == "https://example.test/v1/chat/completions"
    assert cloud_coach._endpoint("https://example.test/v1/") == "https://example.test/v1/chat/completions"
    assert cloud_coach._endpoint("https://example.test/chat/completions") == "https://example.test/chat/completions"
    assert cloud_coach._extract_json("前缀 {\"a\": 1} 后缀") == {"a": 1}

    server, captured = make_ai_server()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        result = cloud_coach.generate(session_dir, base, "test-key", "vision-test", timeout=10)
        assert result["available"] is True, result
        assert result["model"] == "vision-test" and result["confidence"] == "medium", result
        assert result["summary"].startswith("转体充分"), result
        assert result["strengths"] == ["转体引拍清晰", "随挥完整"]
        assert result["priorities"][0]["title"] == "击球前蓄力不足"
        assert result["training_plan"][0]["dose"] == "3 组 × 10 次"
        assert result["images_sent"] == 1 and result["disclaimer"]
        request = captured["requests"][0]
        assert request["path"] == "/v1/chat/completions", request["path"]
        assert request["headers"].get("Authorization") == "Bearer test-key"
        assert request["body"]["model"] == "vision-test"
        content = request["body"]["messages"][1]["content"]
        assert content[0]["type"] == "text" and "跑动估算" in content[0]["text"] and "120.3" in content[0]["text"]
        assert content[0]["text"].count("蓄力") >= 1
        assert content[1]["type"] == "image_url" and content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        bad = cloud_coach.generate(session_dir, base, "test-key", "vision-test", timeout=10)
        assert bad["available"] is False and "AI 教练接口调用失败" in bad["reason"], bad
    finally:
        server.shutdown()
        server.server_close()
    print("PASS cloud AI coach endpoint, multimodal request, normalization and errors")


def test_queue_and_worker(temp_root):
    records = temp_root / "records"
    cloud = temp_root / "drive" / "TennisCoach"
    bundle_fixture = make_bundle_fixture(temp_root)
    session = make_session(records)
    queued = cloud_queue.create_job(session, cloud, bundle_fixture)
    assert queued["status"] == "queued" and queued["job_id"] == session.name, queued
    inbox = cloud / "inbox" / session.name
    job = json.loads((inbox / "job.json").read_text(encoding="utf-8"))
    assert job["video_file"] == "source.avi" and job["video_size"] == (session / "source.avi").stat().st_size
    assert job["court_corners"] == CORNERS and job["options"]["stroke_hint"] == "backhand"
    assert job["options"]["max_swings"] == 6 and job["options"]["roi"] == [0.0, 0.0, 1.0, 1.0]
    assert job["training_date"] == "2026-12-18" and job["requested"] == ["pose", "footwork", "ai_coach"]
    assert (inbox / "source.avi").is_file()
    runtime = cloud / "runtime"
    for name in cloud_queue.RUNTIME_SCRIPTS:
        assert (runtime / "scripts" / name).is_file(), name
    assert (runtime / "assets" / "pose_landmarker_full.task").stat().st_size > 1_000_000
    assert (runtime / "requirements-cloud.txt").is_file()
    local_record = json.loads((session / "cloud_job.json").read_text(encoding="utf-8"))
    assert local_record["status"] == "queued" and local_record["job_id"] == session.name
    assert cloud_queue.create_job(session, cloud, bundle_fixture)["status"] == "queued"
    assert cloud_queue.queue_status(cloud, "missing-job") is None
    print("PASS queue layout, job metadata, runtime copy and idempotent enqueue")

    failed = cloud_worker.process_once(cloud, runner=lambda *_: (_ for _ in ()).throw(RuntimeError("模拟失败")))
    assert failed["status"] == "failed" and "模拟失败" in failed["error"], failed
    assert (cloud / "failed" / session.name / "error.json").is_file()
    state = cloud_queue.cloud_state(session, cloud)
    assert state["status"] == "failed" and "模拟失败" in state["error"], state

    traversal_seen = temp_root / "evil.mp4"
    traversal_seen.write_bytes(b"not a video")
    bad_id = "20261220-traversal"
    bad_inbox = cloud / "inbox" / bad_id
    bad_inbox.mkdir(parents=True)
    (bad_inbox / "job.json").write_text(json.dumps({
        "job_id": bad_id, "video_file": "../../evil.mp4", "options": {},
    }), encoding="utf-8")
    blocked = cloud_worker.process_once(cloud, runner=lambda *_: None)
    assert blocked["status"] == "failed" and "文件名无效" in blocked["error"], blocked
    assert not (cloud / "outbox" / bad_id).exists()
    shutil.rmtree(cloud / "failed" / bad_id, ignore_errors=True)
    print("PASS worker rejects path traversal in job metadata")

    retried = cloud_queue.retry_job(session, cloud)
    assert retried["status"] == "queued" and (cloud / "inbox" / session.name / "job.json").is_file()
    assert not (cloud / "failed" / session.name).exists()
    assert cloud_queue.cloud_state(session, cloud)["status"] == "queued"
    print("PASS worker failure records error and retry requeues")

    stale_id = "20261220-stale"
    stale = cloud / "working" / stale_id
    stale.mkdir(parents=True)
    (stale / "job.json").write_text(json.dumps({"job_id": stale_id}), encoding="utf-8")
    status_file = stale / "status.json"
    status_file.write_text(json.dumps({"stage": "pose"}), encoding="utf-8")
    old = 1_600_000_000
    os.utime(status_file, (old, old))
    assert cloud_worker.recover_stale(cloud, 10) == [stale_id]
    assert (cloud / "inbox" / stale_id / "job.json").is_file() and not stale.exists()
    shutil.rmtree(cloud / "inbox" / stale_id)
    print("PASS stale working job recovery")

    def write_valid_analysis(job_payload, workdir, video_path):
        workdir = Path(workdir)
        analysis = make_minimal_analysis()
        analysis["video"]["file"] = Path(video_path).name
        (workdir / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
        (workdir / "tracking.json").write_text(json.dumps(synthetic_tracking()), encoding="utf-8")

    server, captured = make_ai_server()
    try:
        ai_args = {
            "ai_base": f"http://127.0.0.1:{server.server_port}",
            "ai_key": "queue-key", "ai_model": "vision-queue",
        }
        result = cloud_worker.process_once(cloud, runner=write_valid_analysis, **ai_args)
        assert result["status"] == "done", result
        assert result["footwork"] is True and result["ai_coach"] is True, result
        done = cloud_queue.queue_status(cloud, session.name)
        assert done["status"] == "done" and done["has_result"] is True, done
        assert not (cloud / "working" / session.name).exists()
        assert len(captured["requests"]) == 1
        try:
            cloud_queue.create_job(session, cloud, bundle_fixture)
            raise AssertionError("done result must be imported before resending")
        except ValueError as exc:
            assert "待导入" in str(exc)
        print("PASS worker success pipeline with footwork and AI coach")

        imported = cloud_queue.import_result(session, cloud)
        assert imported["status"] == "imported" and imported["footwork"] is True and imported["ai_coach"] is True
        assert imported["files_imported"] >= 8, imported
        for relative in ("inbox", "working", "outbox", "failed"):
            assert not (cloud / relative / session.name).exists(), relative
        local_foot = json.loads((session / "footwork.json").read_text(encoding="utf-8"))
        assert local_foot["available"] is True and local_foot["distance_m"] > 4.0
        local_ai = json.loads((session / "cloud_coach.json").read_text(encoding="utf-8"))
        assert local_ai["available"] is True and local_ai["priorities"][0]["title"] == "击球前蓄力不足"
        local_session = json.loads((session / "session.json").read_text(encoding="utf-8"))
        assert local_session["summary"]["id"] == session.name
        assert local_session["summary"]["training_date"] == "2026-12-18"
        assert local_session["summary"]["stroke"] == "backhand"
        assert local_session["meta"]["cloud_processed"] is True
        assert (session / "source.avi").is_file()
        assert cloud_queue.cloud_state(session, cloud)["status"] == "imported"
        print("PASS import merges result, preserves id/date/stroke and cleans cloud task")
    finally:
        server.shutdown()
        server.server_close()

    mismatch = temp_root / "mismatch"
    session_dir = make_session(mismatch, "20261220-mismatch")
    outbox = cloud / "outbox" / session_dir.name
    outbox.mkdir(parents=True)
    (outbox / "result.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    with zipfile.ZipFile(outbox / "result.zip", "w") as archive:
        archive.writestr("session.json", json.dumps({"summary": {"id": "someone-else"}}))
        archive.writestr("cloud_coach.json", json.dumps({"available": False}))
    try:
        cloud_queue.import_result(session_dir, cloud)
        raise AssertionError("mismatched session must be rejected")
    except ValueError as exc:
        assert "不匹配" in str(exc)
    assert outbox.is_dir() and not (session_dir / "cloud_coach.json").exists()

    with zipfile.ZipFile(outbox / "result.zip", "w") as archive:
        archive.writestr("../escaped.txt", "bad")
        archive.writestr("session.json", json.dumps({"summary": {"id": session_dir.name}}))
    try:
        cloud_queue.import_result(session_dir, cloud)
        raise AssertionError("zip traversal must be rejected")
    except ValueError as exc:
        assert "非法路径" in str(exc)
    assert not (temp_root / "escaped.txt").exists() and not (mismatch / "escaped.txt").exists()
    shutil.rmtree(cloud / "outbox" / session_dir.name, ignore_errors=True)
    print("PASS import rejects mismatched ids and zip path traversal")

    empty_session = temp_root / "records" / "20261220-novideo"
    empty_session.mkdir(parents=True)
    try:
        cloud_queue.create_job(empty_session, cloud, bundle_fixture)
        raise AssertionError("session without video must be rejected")
    except ValueError as exc:
        assert "没有保存原视频" in str(exc)
    print("PASS enqueue rejects records without a source video")


def main():
    temp_root = Path(tempfile.mkdtemp(prefix="verify-cloud-", dir=ROOT)).resolve()
    try:
        test_footwork(temp_root)
        test_cloud_coach(temp_root)
        test_queue_and_worker(temp_root)
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
    print("ALL V0.6 CLOUD CHECKS PASSED")


if __name__ == "__main__":
    main()
