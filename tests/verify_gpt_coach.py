"""Focused checks for v0.8.0: GPT deep-coach pack, history/profile, review import and APIs."""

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
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bundle" / "scripts"))

import cv2
import numpy as np

import coach_report
import coaching
import gpt_coach
import playback


BUNDLE = ROOT / "bundle"
CURRENT_ID = "20261220-gptpack01"


REVIEW = {
    "summary": "合成 GPT 复盘：整体转体引拍清楚，优先解决下肢启动与击球前蓄力衔接。",
    "overall_score": 78,
    "confidence": "medium",
    "strengths": ["转体引拍清晰", "击球空间较稳定"],
    "dimensions": [
        {"name": "准备与脚步", "score": 72, "status": "info", "evidence": "合成画面中启动略晚。"},
        {"name": "转体引拍", "score": 84, "status": "good", "evidence": "肩线转动充分。"},
        {"name": "动力链时序", "score": 68, "status": "watch", "evidence": "髋部启动可以更早。"},
        {"name": "随挥平衡", "score": None, "status": "unknown", "evidence": "部分画面被裁切。"},
    ],
    "priorities": [
        {
            "title": "下肢蓄力启动偏晚",
            "severity": "high",
            "ball_ids": [0],
            "timestamps": [5.14],
            "evidence": "合成画面显示触球前膝髋启动滞后。",
            "why": "准备节奏偏慢，力量更多依赖上肢补足。",
            "drill": "做分腿垫步后立即蹬转的原地挥拍。",
            "cue": "先踩地，再转髋。",
            "target": "触球前能先看到髋部转动，而不是手臂先拉走。",
        },
        {
            "title": "随挥收拍偏低",
            "severity": "medium",
            "ball_ids": [0],
            "timestamps": [5.14],
            "evidence": "合成样本随挥结束位置偏低。",
            "why": "击球后重心没有继续向前上方送。",
            "drill": "慢速挥拍停在同侧肩上方。",
            "cue": "把拍子送到肩。",
            "target": "连续 10 球至少有 7 球收拍到位。",
        },
    ],
    "swing_notes": [
        {"ball_id": 0, "time_s": 5.14, "observation": "引拍转肩清楚。", "suggestion": "保持转肩，提前启动下肢。"}
    ],
    "training_plan": [
        {"title": "分腿垫步 + 蹬转", "detail": "教练抛球或发球机慢球，落地后先蹬转再挥拍。", "dose": "3 组 × 10 次"},
        {"title": "随挥定格", "detail": "击球后保持随挥结束姿势 2 秒。", "dose": "3 组 × 8 次"},
    ],
    "checkpoints": ["触球前膝髋先启动", "随挥收拍到肩上方"],
    "limitations": ["合成夹具只有一个球，不能代表真实训练稳定性。"],
}


def previous_session(records):
    folder = records / "20261218-prev0001"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "session.json").write_text(json.dumps({
        "version": "0.8.0",
        "summary": {
            "id": folder.name,
            "training_date": "2026-12-18",
            "created_at": "2026-12-18T18:00:00",
            "video_name": "合成历史正手",
            "stroke": "forehand",
            "stroke_label": "正手",
            "scene": "ball_machine",
            "scene_label": "发球机",
            "total_swings": 8,
            "valid_swings": 7,
            "score": 71,
            "summary": "合成历史训练摘要",
            "top_issue": "引拍偏晚",
        },
        "coaching": {"summary": "合成历史训练"},
        "meta": {"training_date": "2026-12-18", "stroke_hint": "forehand", "scene": "ball_machine"},
    }, ensure_ascii=False), encoding="utf-8")
    (folder / "gpt_review.json").write_text(json.dumps({
        "available": True,
        "overall_score": 65,
        "summary": "上次 AI 复盘摘要",
        "priorities": [{"title": "引拍偏晚"}],
    }, ensure_ascii=False), encoding="utf-8")


def test_selection():
    rows = []
    for index in range(8):
        arm_early = index == 1
        sequential = index in (0, 7)
        issues = ["击球前屈膝蓄力偏少"] if index == 2 else []
        goodness = 5.0 if sequential else 1.5
        if arm_early:
            goodness = -3.0
        if issues:
            goodness -= 2.0
        rows.append({
            "id": index,
            "time_s": 2.0 + index * 3.0,
            "guess": "forehand",
            "label": "正手",
            "pose_quality": 0.9,
            "contact_frame": index * 180,
            "metrics": {},
            "power_chain": {"available": True, "pattern": "arm_early" if arm_early else ("sequential" if sequential else "mixed")},
            "issues": issues,
            "arm_early": arm_early,
            "sequential": sequential,
            "goodness": goodness,
        })
    selected = gpt_coach.select_swings(rows, max_clips=6)
    ids = [item["id"] for item in selected]
    assert len(selected) == 6, ids
    assert selected == sorted(selected, key=lambda item: item["time_s"]), ids
    assert 0 in ids and 1 in ids and 2 in ids, ids
    reasons = " ".join(reason for item in selected for reason in item["reasons"])
    assert "动作表现相对较稳" in reasons, selected
    assert "优先观察或需要纠正" in reasons, selected
    assert "疑似上肢抢在髋肩之前发力" in reasons, selected
    assert "动力链峰值顺接较好" in reasons, selected
    assert all("raw" not in item for item in selected)
    assert gpt_coach.select_swings(rows, max_clips=1)[0]["id"] in range(8)
    print("PASS representative swing selection coverage and reasons")


def prepare_records(temp_root):
    records = temp_root / "records"
    records.mkdir()
    session_dir = records / CURRENT_ID
    create_synthetic_session(session_dir)
    previous_session(records)
    profile_path = temp_root / "coach_profile.json"
    gpt_coach.save_profile(profile_path, "目标：正手更省力，解决发球机来球顶住的问题。")
    return records, session_dir, profile_path


def create_synthetic_session(session_dir):
    session_dir.mkdir(parents=True)
    swing_dir = session_dir / "swings" / "s00"
    swing_dir.mkdir(parents=True)

    writer = cv2.VideoWriter(
        str(session_dir / "source.mp4"),
        cv2.VideoWriter_fourcc(*"mp4v"),
        30,
        (640, 360),
    )
    assert writer.isOpened(), "cv2 could not open synthetic video writer"
    for index in range(180):
        frame = np.full((360, 640, 3), (52, 92, 66), np.uint8)
        cv2.rectangle(frame, (60, 35), (580, 330), (225, 235, 228), 2)
        cv2.line(frame, (60, 265), (580, 265), (205, 220, 212), 1)
        x = 110 + int(index * 2.2)
        y = 170 + int(28 * np.sin(index / 10.0))
        cv2.circle(frame, (x, y), 12, (74, 225, 160), -1)
        cv2.putText(frame, f"{index / 30.0:.1f}s", (18, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (245, 250, 245), 1, cv2.LINE_AA)
        writer.write(frame)
    writer.release()

    phase_frames = (60, 78, 86, 90, 95, 110)
    for frame_index in phase_frames:
        frame = np.full((180, 240, 3), (58, 98, 72), np.uint8)
        cv2.circle(frame, (60 + (frame_index - 60) * 2, 90), 22, (74, 225, 160), -1)
        cv2.putText(frame, f"f{frame_index}", (14, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (245, 250, 245), 1, cv2.LINE_AA)
        cv2.imwrite(str(swing_dir / f"f{frame_index:06d}.jpg"), frame)
    strip = np.full((200, 480, 3), (42, 76, 58), np.uint8)
    for index, frame_index in enumerate(phase_frames):
        left = (index % 3) * 160
        top = (index // 3) * 100
        cv2.rectangle(strip, (left + 6, top + 6), (left + 154, top + 94), (180, 205, 188), 1)
        cv2.putText(strip, f"f{frame_index}", (left + 20, top + 56), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (235, 245, 238), 1, cv2.LINE_AA)
    cv2.imwrite(str(session_dir / "strip_s00.jpg"), strip)
    cv2.imwrite(str(session_dir / "overview.jpg"), strip)

    segments = [
        {"key": "knee", "label": "下肢蹬伸", "short": "膝", "unit": "°/s", "peak": 180.0, "peak_time_s": -0.35, "relative_ms": -350},
        {"key": "hip", "label": "髋部旋转", "short": "髋", "unit": "°/s", "peak": 142.0, "peak_time_s": -0.25, "relative_ms": -250},
        {"key": "shoulder", "label": "肩部旋转", "short": "肩", "unit": "°/s", "peak": 260.0, "peak_time_s": -0.15, "relative_ms": -150},
        {"key": "elbow", "label": "持拍侧肘部伸展", "short": "肘", "unit": "°/s", "peak": 305.0, "peak_time_s": -0.06, "relative_ms": -60},
        {"key": "hand", "label": "持拍手加速", "short": "手", "unit": "躯干长/秒", "peak": 5.8, "peak_time_s": -0.02, "relative_ms": -20},
    ]
    power_chain = {
        "available": True,
        "reason": "",
        "available_swings": 1,
        "total_valid": 1,
        "window_s": [-0.55, 0.2],
        "segments": segments,
        "order": ["knee", "hip", "shoulder", "elbow", "hand"],
        "order_label": "膝 → 髋 → 肩 → 肘 → 手",
        "matched": 4,
        "pair_total": 4,
        "sequence_score": 92,
        "pattern": "sequential",
        "status": "good",
        "arm_early": False,
        "arm_early_swings": 0,
        "headline": "合成挥拍呈下肢 → 髋 → 肩 → 肘 → 手顺序。",
        "evidence": "合成夹具的峰值顺序用于验证数据流。",
        "cue": "保持下肢先启动。",
        "note": coaching.POWER_CHAIN_DISCLAIMER,
        "confidence": "medium",
    }
    analysis = {
        "video": {"file": "source.mp4", "fps": 30, "duration_s": 6.0, "size": [640, 360]},
        "racket_hand": "right",
        "pose_detection_rate": 0.86,
        "swings_detected": 1,
        "swings": [{
            "id": 0,
            "dir": "swings/s00",
            "frame_size": [180, 240],
            "frames": list(range(50, 121)),
            "crop_box": [0, 0, 640, 360],
            "contact_from_sound": False,
            "phases": {
                "ready": 60,
                "backswing": 78,
                "forward": 86,
                "contact": 90,
                "extension": 95,
                "finish": 110,
            },
            "metrics": {
                "elbow_angle_contact": 120.4,
                "elbow_angle_backswing": 116.4,
                "off_arm_elbow_backswing": 153.0,
                "knee_min_hitting_side": 158.2,
                "knee_min_other_side": 151.6,
                "knee_at_contact_avg": 162.2,
                "hip_shoulder_separation_max": 16.0,
                "shoulder_rotation_range": 83.3,
                "contact_height": 0.62,
                "contact_side_reach": 0.76,
                "stance_width": 0.69,
                "trunk_lean_deg": 1.9,
                "head_movement": 0.04,
                "finish_height": 0.10,
                "peak_hand_speed": 31.3,
                "backswing_to_contact_s": 0.23,
                "two_hands_at_contact": False,
            },
            "guess": "forehand",
            "pose_quality": 0.86,
            "contact_frame": 90,
            "strip": "strip_s00.jpg",
            "time_s": 3.0,
            "power_chain": power_chain,
        }],
    }
    meta = {
        "training_date": "2026-12-20",
        "created_at": "2026-12-20T21:00:00",
        "video_name": "合成正手训练.mp4",
        "source_file": "source.mp4",
        "stroke_hint": "forehand",
        "hand": "right",
        "scene": "ball_machine",
        "roi": [0.0, 0.0, 1.0, 1.0],
        "start": 0.0,
        "end": 6.0,
        "max_swings": 2,
        "source_fps": 30,
        "source_duration_s": 6.0,
        "source_size": [640, 360],
    }
    (session_dir / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
    (session_dir / "session_meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    payload = coach_report.generate_session(session_dir, meta)
    assert payload["summary"]["total_swings"] == 1
    assert payload["summary"]["top_issue"] == "击球前屈膝蓄力偏少", payload["summary"]


def test_history_and_pack(records, session_dir, profile_path):
    history_profile, recent_rows = gpt_coach.build_history(records, CURRENT_ID, profile_path)
    assert history_profile["notes"].startswith("目标：正手更省力"), history_profile
    assert history_profile["same_stroke_sessions"] == 2, history_profile
    assert len(recent_rows) == 2, recent_rows
    recurring = {item["title"] for item in history_profile["recurring_issues"]}
    assert "击球前屈膝蓄力偏少" in recurring and "引拍偏晚" in recurring, recurring
    assert history_profile["previous_ai_priorities"], history_profile
    assert history_profile["previous_ai_priorities"][0]["overall_score"] == 65

    meta = gpt_coach.build_pack(session_dir, records, profile_path, max_clips=8)
    pack_dir = session_dir / gpt_coach.PACK_DIR
    pack_zip = session_dir / gpt_coach.PACK_ZIP
    assert meta["clip_count"] == 1 and meta["selected_ball_ids"] == [0], meta
    assert meta["keyframe_count"] >= 4, meta
    assert pack_dir.is_dir() and pack_zip.is_file() and pack_zip.stat().st_size > 10000
    required = [
        "01_selected_clips.mp4", "02_selected_slow.mp4", "analysis_data.json",
        "training_history.json", "personal_profile.json", "manifest.json",
        "response_schema.json", "gpt_prompt.txt", "README.txt",
    ]
    for name in required:
        assert (pack_dir / name).is_file(), name
    normal_duration = playback.duration(pack_dir / "01_selected_clips.mp4")
    slow_duration = playback.duration(pack_dir / "02_selected_slow.mp4")
    assert normal_duration > 1.5, normal_duration
    assert slow_duration > normal_duration * 1.6, (normal_duration, slow_duration)

    manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["source_video"] == "source.mp4", manifest
    assert manifest["clips"][0]["ball_id"] == 0, manifest
    prompt = (pack_dir / "gpt_prompt.txt").read_text(encoding="utf-8")
    assert "01_selected_clips.mp4" in prompt and "第 0 球" in prompt
    assert "目标：正手更省力" in prompt and "此前 AI 复盘的优先项" in prompt
    history = json.loads((pack_dir / "training_history.json").read_text(encoding="utf-8"))
    assert history["current_session_id"] == CURRENT_ID and len(history["recent_same_stroke"]) == 2
    profile = json.loads((pack_dir / "personal_profile.json").read_text(encoding="utf-8"))
    assert profile["notes"].startswith("目标：正手更省力")
    data = json.loads((pack_dir / "analysis_data.json").read_text(encoding="utf-8"))
    assert data["selected_swings"][0]["id"] == 0
    assert data["selected_swings"][0]["reasons"]

    with zipfile.ZipFile(pack_zip) as archive:
        assert archive.testzip() is None
        names = archive.namelist()
        assert "gpt_pack/01_selected_clips.mp4" in names
        assert "gpt_pack/02_selected_slow.mp4" in names
        assert "gpt_pack/gpt_prompt.txt" in names
    assert (session_dir / gpt_coach.PACK_META).is_file()
    print("PASS GPT pack videos, slow motion, manifest, history, profile and zip")


def test_multi_clip_concat(temp_root, profile_path):
    records = temp_root / "multi-records"
    records.mkdir()
    session_dir = records / "00000000-multi001"
    create_synthetic_session(session_dir)
    for swing_id in (1, 2):
        shutil.copytree(
            session_dir / "swings" / "s00",
            session_dir / "swings" / f"s{swing_id:02d}",
        )
        shutil.copyfile(
            session_dir / "strip_s00.jpg",
            session_dir / f"strip_s{swing_id:02d}.jpg",
        )
    analysis = json.loads((session_dir / "analysis.json").read_text(encoding="utf-8"))
    base = analysis["swings"][0]
    swings = []
    for swing_id, time_s, quality in ((0, 1.2, 0.9), (1, 3.0, 0.8), (2, 4.6, 0.7)):
        swing = json.loads(json.dumps(base))
        swing["id"] = swing_id
        swing["time_s"] = time_s
        swing["contact_frame"] = 60 + int(time_s * 30)
        swing["dir"] = f"swings/s{swing_id:02d}"
        swing["strip"] = f"strip_s{swing_id:02d}.jpg"
        swing["pose_quality"] = quality
        swings.append(swing)
    analysis["swings"] = swings
    analysis["swings_detected"] = 3
    (session_dir / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
    payload = coach_report.generate_session(session_dir)
    assert payload["summary"]["total_swings"] == 3

    meta = gpt_coach.build_pack(session_dir, records, profile_path, max_clips=3)
    pack_dir = session_dir / gpt_coach.PACK_DIR
    assert meta["clip_count"] == 3, meta
    assert meta["selected_ball_ids"] == [0, 1, 2], meta
    assert meta["keyframe_count"] == 18, meta
    manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    assert [item["ball_id"] for item in manifest["clips"]] == [0, 1, 2]
    normal_duration = playback.duration(pack_dir / "01_selected_clips.mp4")
    slow_duration = playback.duration(pack_dir / "02_selected_slow.mp4")
    assert 7.5 < normal_duration < 10.5, normal_duration
    assert slow_duration > normal_duration * 1.7, (normal_duration, slow_duration)
    print("PASS multi-clip cut, concat, slow motion duration and keyframe mapping")


def test_review_import_and_report(session_dir):
    raw = json.dumps(REVIEW, ensure_ascii=False)
    for label, text in (
        ("plain", raw),
        ("fenced", "```json\n" + raw + "\n```"),
        ("explained", "下面是复盘结果：\n" + raw + "\n请查收。"),
    ):
        parsed = gpt_coach._extract_json(text)
        assert parsed["summary"] == REVIEW["summary"], label
    try:
        gpt_coach.import_review(session_dir, "这里没有 JSON")
        raise AssertionError("invalid text must fail")
    except ValueError as exc:
        assert "JSON" in str(exc)

    review = gpt_coach.import_review(session_dir, "```json\n" + raw + "\n```", model="GPT test")
    assert review["available"] is True and review["overall_score"] == 78
    assert review["priorities"][0]["title"] == "下肢蓄力启动偏晚"
    assert review["dimensions"][-1]["status"] == "unknown"
    assert (session_dir / gpt_coach.REVIEW_FILE).is_file()
    assert (session_dir / gpt_coach.REVIEW_RAW_FILE).is_file()

    payload = coach_report.generate_session(session_dir)
    assert payload["summary"]["ai_review_score"] == 78, payload["summary"]
    assert payload["summary"]["ai_review_top_issue"] == "下肢蓄力启动偏晚"
    report = (session_dir / "report.html").read_text(encoding="utf-8")
    assert "GPT 深度教练复盘" in report and "下肢蓄力启动偏晚" in report
    assert "AI 评分 78 / 100" in report
    print("PASS GPT JSON extraction formats, import, session summary and HTML report")


def call(base, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(base + "/api/" + path, data=data)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch(base, path):
    with urllib.request.urlopen(base + path, timeout=30) as response:
        return response.read(), response.headers.get("Content-Type", "")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_api(temp_root, records, session_dir):
    home = temp_root / "home"
    home.mkdir()
    gpt_coach.save_profile(home / "coach_profile.json", "目标：正手更省力，解决发球机来球顶住的问题。")
    port = free_port()
    env = dict(os.environ, TENNIS_COACH_HOME=str(home), TENNIS_COACH_NO_SHORTCUT="1")
    python = BUNDLE / "python.exe"
    if not python.is_file():
        python = Path(sys.executable)
    proc = subprocess.Popen(
        [str(python), "-B", "-X", "utf8", "scripts/studio.py", "--no-browser", "--port", str(port)],
        cwd=BUNDLE, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if call(base, "health")["version"] == "0.8.0":
                    break
            except OSError:
                time.sleep(0.15)
        else:
            raise RuntimeError("studio did not start for GPT API test")
        call(base, "settings", {"records_dir": str(records), "migrate": False})
        sessions = call(base, "sessions")["sessions"]
        assert {item["id"] for item in sessions} == {CURRENT_ID, "20261218-prev0001"}, sessions

        detail = call(base, f"sessions/{CURRENT_ID}")
        assert detail["gpt_pack"] and detail["gpt_pack"]["zip_url"].endswith(gpt_coach.PACK_ZIP)
        assert detail["gpt_pack"]["prompt_url"].endswith("gpt_prompt.txt")
        assert detail["gpt_review"]["overall_score"] == 78
        assert detail["coach_profile"]["notes"].startswith("目标：正手更省力")

        rebuilt = call(base, f"sessions/{CURRENT_ID}/ai-coach/pack", {"max_clips": 8})
        assert rebuilt["ok"] is True and rebuilt["pack"]["clip_count"] == 1
        assert "01_selected_clips.mp4" in rebuilt["prompt"]
        zip_bytes, _ = fetch(base, rebuilt["pack"]["zip_url"])
        assert zip_bytes[:2] == b"PK" and len(zip_bytes) > 10000
        prompt_bytes, _ = fetch(base, rebuilt["pack"]["prompt_url"])
        assert "response_schema.json" in prompt_bytes.decode("utf-8")

        profile = call(base, "coach-profile", {"notes": "更新后的个人目标：发球后第一拍更主动。"})
        assert profile["profile"]["notes"].startswith("更新后的个人目标")
        detail = call(base, f"sessions/{CURRENT_ID}")
        assert detail["coach_profile"]["notes"].startswith("更新后的个人目标")

        updated = dict(REVIEW)
        updated["summary"] = "接口导入的新复盘结论"
        updated["overall_score"] = 83
        updated["priorities"] = [dict(REVIEW["priorities"][0], title="接口导入的新优先项")]
        imported = call(base, f"sessions/{CURRENT_ID}/ai-coach/import", {"text": json.dumps(updated, ensure_ascii=False)})
        assert imported["review"]["overall_score"] == 83
        detail = call(base, f"sessions/{CURRENT_ID}")
        assert detail["gpt_review"]["summary"] == "接口导入的新复盘结论"
        assert detail["summary"]["ai_review_score"] == 83
        report_bytes, _ = fetch(base, detail["report_url"])
        report = report_bytes.decode("utf-8")
        assert "接口导入的新复盘结论" in report and "接口导入的新优先项" in report
        print("PASS GPT pack/profile/review APIs, downloads and regenerated report")
    finally:
        request = home / "close-studio.request"
        try:
            request.parent.mkdir(parents=True, exist_ok=True)
            request.write_text("verify80", encoding="utf-8")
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
    temp_root = Path(tempfile.mkdtemp(prefix="verify80-", dir=ROOT)).resolve()
    try:
        test_selection()
        records, session_dir, profile_path = prepare_records(temp_root)
        test_history_and_pack(records, session_dir, profile_path)
        test_multi_clip_concat(temp_root, profile_path)
        test_review_import_and_report(session_dir)
        test_api(temp_root, records, session_dir)
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
    print("ALL V0.8 CHECKS PASSED")


if __name__ == "__main__":
    main()
