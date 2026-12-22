"""Build GPT-ready video analysis packs and import structured GPT reviews.

The local workbench measures and preselects evidence; the user can send the
pack to a video-capable model for interpretation. All generated media stays
inside the chosen local training record directory.
"""

from collections import Counter
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

import imageio_ffmpeg

import coaching
import playback


VERSION = coaching.VERSION
PACK_DIR = "gpt_pack"
PACK_ZIP = "gpt_coach_pack.zip"
PACK_META = "gpt_pack.json"
REVIEW_FILE = "gpt_review.json"
REVIEW_RAW_FILE = "gpt_review_raw.txt"
PROFILE_FILE = "coach_profile.json"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
VIDEO_SUFFIXES = (".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm")
CLIP_PRE_S = 2.0
CLIP_POST_S = 1.2
MAX_CLIPS = 8

RESPONSE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["summary", "priorities"],
    "properties": {
        "summary": {"type": "string", "description": "两到四句中文总体结论"},
        "overall_score": {"type": ["number", "null"], "minimum": 0, "maximum": 100},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "strengths": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
        "dimensions": {
            "type": "array",
            "maxItems": 10,
            "items": {
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string"},
                    "score": {"type": ["number", "null"], "minimum": 0, "maximum": 100},
                    "status": {"type": "string", "enum": ["good", "watch", "info", "unknown"]},
                    "evidence": {"type": "string"},
                },
            },
        },
        "priorities": {
            "type": "array",
            "maxItems": 5,
            "items": {
                "type": "object",
                "required": ["title"],
                "properties": {
                    "title": {"type": "string"},
                    "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                    "ball_ids": {"type": "array", "items": {"type": "integer"}},
                    "timestamps": {"type": "array", "items": {"type": "number"}},
                    "evidence": {"type": "string"},
                    "why": {"type": "string"},
                    "drill": {"type": "string"},
                    "cue": {"type": "string"},
                    "target": {"type": "string"},
                },
            },
        },
        "swing_notes": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {
                    "ball_id": {"type": "integer"},
                    "time_s": {"type": "number"},
                    "observation": {"type": "string"},
                    "suggestion": {"type": "string"},
                },
            },
        },
        "training_plan": {
            "type": "array",
            "maxItems": 5,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "detail": {"type": "string"},
                    "dose": {"type": "string"},
                },
            },
        },
        "checkpoints": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
        "limitations": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
    },
    "additionalProperties": True,
}


def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path, data, compact=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{id(data)}.tmp")
    text = (
        json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if compact else json.dumps(data, ensure_ascii=False, indent=2)
    )
    try:
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _number(value, fallback=None):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return number if math.isfinite(number) else fallback


def _strings(value, limit=6):
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        text = str(item or "").strip()
        if text:
            result.append(text)
        if len(result) >= limit:
            break
    return result


def _extract_json(text):
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("请粘贴 GPT 返回的 JSON，或选择 JSON 文件。")
    candidates = []
    # 1. Fenced JSON code blocks first (prefer longest valid object)
    for match in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", raw, flags=re.I):
        block = match.group(1).strip()
        if block:
            candidates.append(block)
    stripped = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
    stripped = re.sub(r"\s*```$", "", stripped).strip()
    candidates.append(stripped)
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    # 2. Scan for balanced JSON objects via raw_decode (handles prose with braces)
    decoder = json.JSONDecoder()
    best = None
    best_len = -1
    idx = 0
    while idx < len(raw):
        pos = raw.find("{", idx)
        if pos < 0:
            break
        try:
            obj, end = decoder.raw_decode(raw, pos)
            if isinstance(obj, dict) and (end - pos) > best_len:
                best = obj
                best_len = end - pos
            idx = max(pos + 1, end)
        except ValueError:
            idx = pos + 1
    if best is not None:
        return best
    start, end = stripped.find("{"), stripped.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("没有找到有效的 JSON 对象。请让 GPT 按分析包里的 response_schema.json 输出。")
    try:
        parsed = json.loads(stripped[start:end + 1])
    except ValueError as exc:
        raise ValueError(f"GPT 返回的 JSON 格式不完整：{exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("GPT 复盘结果必须是一个 JSON 对象。")
    return parsed


def _source_video(session_dir):
    for path in sorted(Path(session_dir).glob("source.*")):
        if path.suffix.lower() in VIDEO_SUFFIXES:
            return path
    return None


def _issue_map(coaching_payload):
    result = {}
    for issue in coaching_payload.get("issues") or []:
        if not isinstance(issue, dict):
            continue
        for swing_id in issue.get("swings") or []:
            try:
                key = int(swing_id)
            except (TypeError, ValueError):
                continue
            result.setdefault(key, []).append(str(issue.get("title") or "").strip())
    return result


def _swing_catalog(analysis, coaching_payload):
    coaching_rows = {
        int(row.get("id")): row
        for row in (coaching_payload.get("swings") or [])
        if isinstance(row, dict) and row.get("id") is not None
    }
    issues = _issue_map(coaching_payload)
    rows = []
    for raw in analysis.get("swings") or []:
        if not isinstance(raw, dict) or raw.get("time_s") is None:
            continue
        swing_id = int(raw.get("id", len(rows)))
        info = coaching_rows.get(swing_id, {})
        metrics = dict(info.get("metrics") or {})
        metrics.update(raw.get("metrics") or {})
        chain = raw.get("power_chain") or info.get("power_chain") or {}
        quality = _number(raw.get("pose_quality"), 0.0) or 0.0
        issues_for_ball = [title for title in issues.get(swing_id, []) if title]
        pattern = str(chain.get("pattern") or "")
        arm_early = bool(chain.get("arm_early")) or pattern == "arm_early"
        sequential = pattern in ("sequential", "mostly_sequential") or (chain.get("matched") or 0) >= 3
        goodness = 0.0
        goodness += min(3.0, max(0.0, quality * 3.0))
        goodness += 2.0 if not issues_for_ball else -1.5 * len(issues_for_ball)
        goodness += 1.5 if sequential else 0.0
        goodness -= 3.0 if arm_early else 0.0
        rows.append({
            "id": swing_id,
            "time_s": float(raw.get("time_s") or info.get("time_s") or 0),
            "guess": raw.get("guess") or info.get("guess") or "unknown",
            "label": info.get("label") or coaching.STROKE_LABELS.get(
                raw.get("guess") or info.get("guess") or "unknown", "待确认"
            ),
            "pose_quality": round(quality, 2),
            "contact_frame": raw.get("contact_frame", info.get("contact_frame")),
            "metrics": metrics,
            "power_chain": chain if isinstance(chain, dict) and chain.get("available") else {},
            "issues": issues_for_ball,
            "arm_early": arm_early,
            "sequential": sequential,
            "goodness": round(goodness, 2),
            "raw": raw,
        })
    rows.sort(key=lambda row: (row["time_s"], row["id"]))
    return rows


def select_swings(rows, max_clips=MAX_CLIPS):
    if not rows:
        return []
    max_clips = max(1, min(int(max_clips or MAX_CLIPS), MAX_CLIPS))
    candidates = [row for row in rows if row["pose_quality"] >= 0.65] or list(rows)
    selected = {}
    reasons = {}

    def add(row, reason):
        if row["id"] in selected:
            bucket = reasons.setdefault(row["id"], [])
            if reason not in bucket:
                bucket.append(reason)
            return False
        if len(selected) >= max_clips:
            return False
        selected[row["id"]] = row
        reasons.setdefault(row["id"], []).append(reason)
        return True

    def ranked_desc():
        return sorted(candidates, key=lambda row: (-row["goodness"], -row["pose_quality"], row["time_s"]))

    def ranked_asc():
        return sorted(candidates, key=lambda row: (row["goodness"], row["pose_quality"], row["time_s"]))

    for row in ranked_desc()[:2]:
        add(row, "动作表现相对较稳")
    for row in ranked_asc()[:2]:
        add(row, "优先观察或需要纠正")

    arm_early_rows = [row for row in ranked_asc() if row["arm_early"]]
    for row in arm_early_rows[:2]:
        add(row, "疑似上肢抢在髋肩之前发力")

    chain_good = [row for row in ranked_desc() if row["sequential"]]
    for row in chain_good[:2]:
        add(row, "动力链峰值顺接较好")

    # Ensure mixed sessions represent each present stroke family when slots remain
    if len(selected) < max_clips:
        seen_families = {coaching._stroke_family(item.get("guess")) for item in selected.values()}
        for family in ("forehand", "backhand", "serve"):
            if family in seen_families or len(selected) >= max_clips:
                continue
            fam_rows = [row for row in ranked_desc() if coaching._stroke_family(row.get("guess")) == family and row["id"] not in selected]
            if fam_rows:
                add(fam_rows[0], f"覆盖 {fam_rows[0]['label']} 样本")
                seen_families.add(family)

    if len(selected) < max_clips and candidates:
        remaining_pool = [row for row in sorted(candidates, key=lambda row: row["time_s"]) if row["id"] not in selected]
        needed = min(max_clips - len(selected), len(remaining_pool))
        if needed == 1:
            picks = [remaining_pool[len(remaining_pool) // 2]]
        elif needed > 1:
            picks = [remaining_pool[round(index * (len(remaining_pool) - 1) / (needed - 1))] for index in range(needed)]
        else:
            picks = []
        for row in picks:
            add(row, "均匀覆盖整场训练")
    if len(selected) < min(max_clips, len(candidates)):
        for row in ranked_desc():
            add(row, "补充代表性样本")
            if len(selected) >= min(max_clips, len(candidates)):
                break

    ordered = sorted(selected.values(), key=lambda row: row["time_s"])
    result = []
    for row in ordered:
        clone = dict(row)
        clone.pop("raw", None)
        clone["reasons"] = reasons.get(row["id"], [])
        result.append(clone)
    return result


def _run_ffmpeg(cmd, timeout=180):
    try:
        completed = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf8", errors="replace",
            creationflags=CREATE_NO_WINDOW, timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise ValueError("找不到随包 FFmpeg，无法生成 GPT 视频片段。") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("视频片段生成超时，请缩短原片或稍后重试。") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()[-300:]
        raise ValueError("视频片段生成失败：" + (detail or "FFmpeg 返回错误"))


def _has_audio_stream(ffmpeg, source):
    try:
        completed = subprocess.run(
            [ffmpeg, "-nostdin", "-v", "error", "-i", str(source), "-map", "0:a:0", "-t", "0.02", "-f", "null", "-"],
            capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=15,
        )
        return completed.returncode == 0
    except Exception:
        return False


def _build_clips_single_pass(ffmpeg, source, selected, normal_path, slow_path, progress=None):
    """Render both 1.0x and 0.5x concatenated clips in one FFmpeg filter_complex pass (no double encode)."""
    has_audio = _has_audio_stream(ffmpeg, source)
    cmd = [ffmpeg, "-nostdin", "-v", "error", "-y"]
    if progress is not None:
        cmd += ["-progress", "pipe:1"]
    total_dur = 0.0
    for item in selected:
        start = max(0.0, float(item["clip_start_s"]))
        dur = max(0.2, float(item["clip_end_s"]) - start)
        total_dur += dur
        cmd += ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(source)]
    n = len(selected)
    filters = []
    scale = "scale=w='min(iw,1280)':h='min(ih,1280)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,fps=30,setpts=PTS-STARTPTS"
    concat_inputs = []
    for i in range(n):
        filters.append(f"[{i}:v:0]{scale}[v{i}]")
        if has_audio:
            filters.append(f"[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[a{i}]")
            concat_inputs.append(f"[v{i}][a{i}]")
        else:
            concat_inputs.append(f"[v{i}]")
    if has_audio:
        filters.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=1[vc][ac]")
    else:
        filters.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=0[vc]")
    filters.append("[vc]split=2[vnorm][vslow0]")
    filters.append("[vslow0]setpts=2.0*PTS[vslow]")
    cmd += ["-filter_complex", ";".join(filters)]
    # Output 1: 1.0x normal speed (with audio if present)
    cmd += ["-map", "[vnorm]"]
    if has_audio:
        cmd += ["-map", "[ac]", "-c:a", "aac", "-b:a", "128k"]
    else:
        cmd += ["-an"]
    cmd += [
        "-c:v", "libx264", "-threads", "3", "-preset", "veryfast", "-crf", "22",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(normal_path),
    ]
    # Output 2: 0.5x slow motion directly from decoded frames (no second lossy generation)
    cmd += [
        "-map", "[vslow]", "-an",
        "-c:v", "libx264", "-threads", "3", "-preset", "veryfast", "-crf", "22",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(slow_path),
    ]
    if progress is None:
        _run_ffmpeg(cmd, timeout=240)
        return
    try:
        with subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf8", errors="replace",
            creationflags=CREATE_NO_WINDOW,
        ) as proc:
            for line in proc.stdout:
                key, _, value = line.strip().partition("=")
                if total_dur > 0 and key == "out_time_us" and value.isdigit():
                    progress(min(0.95, max(0.0, int(value) / 1e6 / (total_dur * 2.0))))
            if proc.wait(timeout=240) != 0:
                raise ValueError("视频片段生成失败：FFmpeg 返回错误")
    except FileNotFoundError as exc:
        raise ValueError("找不到随包 FFmpeg，无法生成 GPT 视频片段。") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("视频片段生成超时，请缩短原片或稍后重试。") from exc


def _cut_segment(ffmpeg, source, target, start, duration):
    cmd = [
        ffmpeg, "-nostdin", "-v", "error", "-y",
        "-ss", f"{max(0.0, start):.3f}",
        "-i", str(source),
        "-t", f"{max(0.2, duration):.3f}",
        "-map", "0:V:0", "-map", "0:a:0?",
        "-vf", "scale=w='min(iw,1280)':h='min(ih,1280)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,fps=30",
        "-c:v", "libx264", "-threads", "3", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "128k", "-movflags", "+faststart", str(target),
    ]
    _run_ffmpeg(cmd)


def _concat_segments(ffmpeg, segments, target):
    list_path = Path(segments[0]).parent / "concat.txt"
    lines = [
        "file '" + Path(segment).resolve().as_posix().replace("'", "'\\''") + "'"
        for segment in segments
    ]
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _run_ffmpeg([
        ffmpeg, "-nostdin", "-v", "error", "-y",
        "-f", "concat", "-safe", "0", "-i", str(list_path),
        "-c", "copy", "-movflags", "+faststart", str(target),
    ])


def _make_slow_motion(ffmpeg, source, target):
    _run_ffmpeg([
        ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(source),
        "-map", "0:V:0", "-an",
        "-vf", "setpts=2.0*PTS",
        "-c:v", "libx264", "-threads", "3", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(target),
    ])


def load_profile(profile_path):
    data = _read_json(profile_path, {}) if profile_path else {}
    if not isinstance(data, dict):
        data = {}
    return {
        "notes": str(data.get("notes") or "").strip()[:2000],
        "updated_at": str(data.get("updated_at") or ""),
    }


def save_profile(profile_path, notes):
    profile_path = Path(profile_path)
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    profile = {
        "notes": str(notes or "").strip()[:2000],
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    _write_json(profile_path, profile)
    return profile


def _load_session_rows(records_dir, deleted_ids=None):
    root = Path(records_dir)
    rows = []
    if not root.is_dir():
        return rows
    deleted = set(deleted_ids or ())
    for child in root.iterdir():
        if not child.is_dir() or child.name.startswith(".") or child.is_junction() or child.is_symlink():
            continue
        if child.name in deleted:
            continue
        payload = _read_json(child / "session.json")
        if not isinstance(payload, dict):
            continue
        summary = payload.get("summary")
        if not isinstance(summary, dict):
            continue
        review = _read_json(child / REVIEW_FILE)
        rows.append({
            "id": child.name,
            "summary": summary,
            "review": review if isinstance(review, dict) and review.get("available") else None,
        })
    rows.sort(key=lambda item: (
        str(item["summary"].get("training_date") or ""),
        str(item["summary"].get("created_at") or ""),
        item["id"],
    ))
    return rows


def build_history(records_dir, current_session_id, profile_path=None):
    deleted_ids = set()
    if profile_path:
        tomb = _read_json(Path(profile_path).parent / "deleted_records.json", {})
        if isinstance(tomb, dict):
            deleted_ids = set(tomb.keys())
    rows = _load_session_rows(records_dir, deleted_ids=deleted_ids)
    current = next((item for item in rows if item["id"] == current_session_id), None)
    current_summary = (current or {}).get("summary") or {}
    current_stroke = str(current_summary.get("stroke") or "")
    same_stroke = [item for item in rows if str(item["summary"].get("stroke") or "") == current_stroke]
    recent = same_stroke[-10:] if same_stroke else rows[-10:]
    recurring = Counter()
    for item in same_stroke:
        issue = str(item["summary"].get("top_issue") or "").strip()
        if issue and issue not in ("保持动作稳定", "没有获得可靠的动作数据"):
            recurring[issue] += 1
    previous_reviews = []
    for item in reversed(same_stroke):
        if item["id"] == current_session_id:
            continue
        review = item["review"]
        if not review:
            continue
        previous_reviews.append({
            "date": item["summary"].get("training_date"),
            "session_id": item["id"],
            "overall_score": review.get("overall_score"),
            "summary": str(review.get("summary") or "")[:500],
            "priority_titles": [
                str(priority.get("title") or "")
                for priority in (review.get("priorities") or [])[:3]
                if isinstance(priority, dict) and priority.get("title")
            ],
        })
        if len(previous_reviews) >= 5:
            break
    recent_rows = []
    for item in recent:
        summary = item["summary"]
        review = item["review"] or {}
        recent_rows.append({
            "id": item["id"],
            "date": summary.get("training_date"),
            "stroke": summary.get("stroke"),
            "stroke_label": summary.get("stroke_label"),
            "scene": summary.get("scene"),
            "scene_label": summary.get("scene_label"),
            "local_score": summary.get("score"),
            "ai_score": review.get("overall_score"),
            "top_issue": summary.get("top_issue"),
            "summary": str(summary.get("summary") or "")[:400],
        })
    profile = load_profile(profile_path)
    profile.update({
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "sessions_count": len(rows),
        "same_stroke_sessions": len(same_stroke),
        "current_stroke_label": current_summary.get("stroke_label") or "待确认",
        "recurring_issues": [
            {"title": title, "count": count}
            for title, count in recurring.most_common(6)
        ],
        "previous_ai_priorities": previous_reviews,
        "recent_progress": recent_rows,
    })
    return profile, recent_rows


def _format_issue_lines(issues):
    lines = []
    for issue in issues or []:
        if not isinstance(issue, dict):
            continue
        lines.append(
            f"- {issue.get('title') or '关注项'}（{issue.get('severity') or 'info'}）：{issue.get('evidence') or ''}"
        )
    return lines


def _build_prompt(session_dir, payload, selected, history, source, duration):
    summary = payload.get("summary") or {}
    notes = payload.get("coaching") or {}
    lines = [
        "你是一名专业网球技术教练、动作分析教练和运动生物力学分析师。",
        "我会给你一段网球训练的关键球剪辑视频（按 manifest 顺序拼接），以及本地工作台测量的姿态数据、历史训练摘要和个人档案。",
        "请优先观察视频里的真实动作，再用本地数据辅助定位问题。严格区分三类内容：画面直接可见的事实、基于画面与数据的合理推断、无法确认的内容。",
        "不要编造精确角度、球速、肌肉用力比例或力量传导效率。若某个判断看不清或数据不足，请明确写进 limitations，并降低 confidence。",
        "",
        "【训练信息】",
        f"视频名称：{summary.get('video_name') or '训练视频'}",
        f"训练日期：{summary.get('training_date') or '未知'}；场景：{summary.get('scene_label') or '未分类'}；动作分类：{summary.get('stroke_label') or '待确认'}；持拍手：{summary.get('racket_hand_label') or '自动判断'}",
        f"候选挥拍 {summary.get('total_swings')} 个；精细分析 {summary.get('detailed_swings')} 个；有效样本 {summary.get('valid_swings')} 个；姿态检出率 {summary.get('pose_detection_rate')}",
        f"规则初筛分（仅作同机位趋势参考）：{summary.get('score')} / 100",
        "",
        "【上传文件说明】",
        "01_selected_clips.mp4：从原片剪出的关键球，正常速度，片段顺序见下方。",
        "02_selected_slow.mp4：同一批关键球的 0.5 倍慢动作（无音频）。",
        "analysis_data.json：逐球姿态指标、动力链时序、六维测量和规则关注项。",
        "training_history.json：最近同动作类型的训练摘要和已导入的历史 AI 复盘。",
        "personal_profile.json：长期目标、体感备注、反复出现的问题和最近进度。",
        "manifest.json：每个片段对应的球号、原片时间、选择原因和片段起止时间。",
        "keyframes/：所选球号的动作阶段关键帧。",
        "",
        "【本次剪辑顺序】",
    ]
    for index, item in enumerate(selected, 1):
        start = item.get("clip_start_s")
        end = item.get("clip_end_s")
        c_start = item.get("compiled_start_s")
        c_end = item.get("compiled_end_s")
        compiled_text = f"，成片 {c_start:.1f}s–{c_end:.1f}s（慢放 {c_start*2:.1f}s–{c_end*2:.1f}s）" if c_start is not None and c_end is not None else ""
        lines.append(
            f"片段 {index:02d}：第 {item['id']} 球，原片触球约 {item['time_s']:.2f}s"
            f"（原片 {start:.2f}s–{end:.2f}s{compiled_text}），动作 {item['label']}，姿态质量 {item['pose_quality']}；"
            f"选择原因：{'、'.join(item.get('reasons') or []) or '代表性样本'}"
        )
    dims = notes.get("dimensions") or []
    if dims:
        lines += ["", "【本地六维测量】"]
        for dim in dims:
            lines.append(f"- {dim.get('label')}：{dim.get('status')}；{dim.get('evidence')}；目标：{dim.get('target')}")
    issues = notes.get("issues") or []
    if issues:
        lines += ["", "【本地规则关注项】"] + _format_issue_lines(issues)
    power = notes.get("power_chain") or {}
    if isinstance(power, dict) and power.get("available"):
        lines += [
            "",
            "【动力链时序（单机位代理指标）】",
            f"峰值顺序：{power.get('order_label')}；环节顺接：{power.get('matched')}/{power.get('pair_total')}；{power.get('headline')}",
            str(power.get("evidence") or ""),
            f"动作提示：{power.get('cue') or ''}",
        ]
    lines += [
        "",
        "【个人长期档案与历史】",
        f"个人备注/目标：{history.get('notes') or '未填写'}",
        "反复出现的本地关注项：" + ("；".join(
            f"{item['title']} ×{item['count']}" for item in history.get("recurring_issues") or []
        ) or "暂无"),
    ]
    previous = history.get("previous_ai_priorities") or []
    if previous:
        lines.append("此前 AI 复盘的优先项：")
        for item in previous:
            lines.append(
                f"- {item.get('date') or ''}：{item.get('summary') or ''}"
                f"（优先项：{'、'.join(item.get('priority_titles') or []) or '无'}）"
            )
    else:
        lines.append("此前没有已导入的 AI 复盘。")
    lines += [
        "",
        "【请重点分析】",
        "1. 准备姿势、启动和调整步是否及时，击球空间是否被来球顶住。",
        "2. 引拍时机、转肩幅度、非持拍手作用。",
        "3. 下肢蹬伸、转髋、转肩、肘部、持拍手的先后顺序，是否存在疑似上肢抢发力。",
        "4. 拍头滞后、挥拍轨迹、手腕状态、触球点和随挥是否合理。",
        "5. 重心转移、平衡、回位和动作稳定性。",
        "6. 对比表现较稳和需要纠正的球，指出具体差异和根本原因。",
        "7. 结合我的历史问题，判断这次有没有进步，以及下一次最该练什么。",
        "",
        "【输出要求】",
        "只输出一个合法 JSON 对象，不要 Markdown 代码围栏，不要额外解释。JSON 必须符合随附 response_schema.json 的结构。",
        "每个 priority 尽量附上 ball_ids（对应 manifest 球号）和 timestamps（原片秒数）。evidence 要写画面或数据依据；why 写可能原因；drill 写可执行练法；cue 写一句动作口令；target 写复测标准。",
        "示例骨架：",
        '{"summary":"总体结论","overall_score":72,"confidence":"medium","strengths":["优点"],'
        '"dimensions":[{"name":"脚步到位","score":70,"status":"info","evidence":"画面依据"}],'
        '"priorities":[{"title":"优先问题","severity":"high","ball_ids":[3],"timestamps":[12.4],'
        '"evidence":"画面或数据依据","why":"可能原因","drill":"怎么练","cue":"动作提示","target":"复测标准"}],'
        '"swing_notes":[{"ball_id":3,"time_s":12.4,"observation":"观察","suggestion":"建议"}],'
        '"training_plan":[{"title":"训练项","detail":"做法","dose":"3组×10次"}],'
        '"checkpoints":["复测看什么"],"limitations":["无法确认的内容"]}',
    ]
    return "\n".join(lines)


def _copy_keyframes(session_dir, pack_dir, selected):
    key_root = pack_dir / "keyframes"
    strips_root = pack_dir / "strips"
    phase_names = ("ready", "backswing", "forward", "contact", "extension", "finish")
    copied = 0
    for item in selected:
        raw = item.get("_raw") or {}
        swing_id = int(item.get("id", 0))
        swing_dir = Path(session_dir) / str(raw.get("dir") or f"swings/s{swing_id:02d}")
        phases = raw.get("phases") or {}
        for phase in phase_names:
            frame = phases.get(phase)
            if frame is None:
                continue
            source = swing_dir / f"f{int(frame):06d}.jpg"
            if source.is_file():
                key_root.mkdir(parents=True, exist_ok=True)
                target = key_root / f"ball_{swing_id:02d}_{phase}_f{int(frame):06d}.jpg"
                shutil.copyfile(source, target)
                copied += 1
        strip_name = raw.get("strip") or f"strip_s{swing_id:02d}.jpg"
        strip = Path(session_dir) / str(strip_name)
        if strip.is_file():
            strips_root.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(strip, strips_root / f"ball_{swing_id:02d}.jpg")
    return copied


def _compact_swing(item):
    raw = item.get("_raw") or {}
    return {
        "id": item.get("id"),
        "time_s": item.get("time_s"),
        "label": item.get("label"),
        "guess": item.get("guess"),
        "pose_quality": item.get("pose_quality"),
        "contact_frame": item.get("contact_frame"),
        "phases": raw.get("phases") or {},
        "metrics": item.get("metrics") or {},
        "power_chain": item.get("power_chain") or {},
        "issues": item.get("issues") or [],
        "reasons": item.get("reasons") or [],
        "clip_start_s": item.get("clip_start_s"),
        "clip_end_s": item.get("clip_end_s"),
        "compiled_start_s": item.get("compiled_start_s"),
        "compiled_end_s": item.get("compiled_end_s"),
    }


def build_pack(session_dir, records_dir=None, profile_path=None, max_clips=MAX_CLIPS, progress=None):
    session_dir = Path(session_dir)
    analysis = _read_json(session_dir / "analysis.json")
    if not isinstance(analysis, dict):
        raise FileNotFoundError("analysis.json 尚未生成")
    payload = _read_json(session_dir / "session.json")
    if not isinstance(payload, dict):
        meta = _read_json(session_dir / "session_meta.json", {}) or {}
        notes = coaching.build_coaching(analysis, meta)
        payload = {
            "version": VERSION,
            "summary": {
                "video_name": notes.get("video_name"),
                "training_date": meta.get("training_date"),
                "scene_label": notes.get("scene_label"),
                "stroke_label": notes.get("stroke_label"),
                "racket_hand_label": notes.get("racket_hand_label"),
                "total_swings": notes.get("total_swings"),
                "detailed_swings": notes.get("detailed_swings"),
                "valid_swings": notes.get("valid_swings"),
                "pose_detection_rate": notes.get("pose_detection_rate"),
                "score": notes.get("score"),
            },
            "coaching": notes,
            "meta": meta,
        }
    summary = payload.get("summary") or {}
    notes = payload.get("coaching") or {}
    source = _source_video(session_dir)
    if not source:
        raise ValueError("这条记录没有保存原视频，无法生成 GPT 视频分析包。")
    duration = _number((analysis.get("video") or {}).get("duration_s"), 0.0) or 0.0
    if duration <= 0:
        try:
            duration = playback.duration(source)
        except Exception:
            duration = 0.0
    rows = _swing_catalog(analysis, notes)
    if not rows:
        raise ValueError("没有可用的挥拍候选，无法生成 GPT 视频分析包。")
    selected = select_swings(rows, max_clips=max_clips)
    if not selected:
        raise ValueError("没有挑选到可剪辑的挥拍，请检查姿态分析结果。")
    raw_by_id = {row["id"]: row.pop("raw") for row in rows}
    compiled_cursor = 0.0
    for item in selected:
        raw = raw_by_id.get(item["id"]) or {}
        item["_raw"] = raw
        clip_start = max(0.0, float(item["time_s"]) - CLIP_PRE_S)
        clip_end = float(item["time_s"]) + CLIP_POST_S
        if duration > 0:
            clip_end = min(duration, clip_end)
        clip_dur = max(0.2, clip_end - clip_start)
        item["clip_start_s"] = round(clip_start, 3)
        item["clip_end_s"] = round(clip_end, 3)
        item["compiled_start_s"] = round(compiled_cursor, 3)
        compiled_cursor += clip_dur
        item["compiled_end_s"] = round(compiled_cursor, 3)
    history_profile, recent_rows = build_history(records_dir or session_dir.parent, session_dir.name, profile_path)
    profile = load_profile(profile_path)
    profile.update({
        "notes": profile.get("notes") or "",
        "generated_at": history_profile.get("generated_at"),
        "sessions_count": history_profile.get("sessions_count"),
        "same_stroke_sessions": history_profile.get("same_stroke_sessions"),
        "recurring_issues": history_profile.get("recurring_issues"),
        "previous_ai_priorities": history_profile.get("previous_ai_priorities"),
    })
    prompt = _build_prompt(session_dir, payload, selected, history_profile, source, duration)

    temp_root = Path(tempfile.mkdtemp(prefix=".gpt-pack-", dir=str(session_dir)))
    pack_dir = temp_root / PACK_DIR
    pack_dir.mkdir(parents=True)
    try:
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        normal_path = pack_dir / "01_selected_clips.mp4"
        slow_path = pack_dir / "02_selected_slow.mp4"
        _build_clips_single_pass(ffmpeg, source, selected, normal_path, slow_path, progress=progress)
        keyframe_count = _copy_keyframes(session_dir, pack_dir, selected)
        overview = session_dir / "overview.jpg"
        if overview.is_file():
            shutil.copyfile(overview, pack_dir / "overview.jpg")

        manifest = {
            "version": VERSION,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "session": summary,
            "source_video": source.name,
            "source_duration_s": round(duration, 3),
            "videos": [
                {"file": "01_selected_clips.mp4", "speed": "1.0x", "audio": True},
                {"file": "02_selected_slow.mp4", "speed": "0.5x", "audio": False},
            ],
            "selected_count": len(selected),
            "total_swings": len(rows),
            "keyframe_count": keyframe_count,
            "clips": [
                {
                    "order": index + 1,
                    "ball_id": item["id"],
                    "source_time_s": round(item["time_s"], 3),
                    "clip_start_s": item["clip_start_s"],
                    "clip_end_s": item["clip_end_s"],
                    "compiled_start_s": item["compiled_start_s"],
                    "compiled_end_s": item["compiled_end_s"],
                    "slow_start_s": round(item["compiled_start_s"] * 2.0, 3),
                    "slow_end_s": round(item["compiled_end_s"] * 2.0, 3),
                    "label": item["label"],
                    "reasons": item.get("reasons") or [],
                    "issues": item.get("issues") or [],
                    "pose_quality": item["pose_quality"],
                    "power_chain": {
                        "available": bool((item.get("power_chain") or {}).get("available")),
                        "pattern": (item.get("power_chain") or {}).get("pattern"),
                        "order_label": (item.get("power_chain") or {}).get("order_label"),
                        "matched": (item.get("power_chain") or {}).get("matched"),
                    },
                }
                for index, item in enumerate(selected)
            ],
        }
        _write_json(pack_dir / "manifest.json", manifest, compact=True)
        compact_selected = [_compact_swing(item) for item in selected]
        analysis_data = {
            "version": VERSION,
            "session_id": summary.get("id") or session_dir.name,
            "stroke": summary.get("stroke"),
            "stroke_label": summary.get("stroke_label"),
            "score": summary.get("score"),
            "dimensions": notes.get("dimensions") or [],
            "issues": notes.get("issues") or [],
            "power_chain": notes.get("power_chain") or {},
            "selected_swings": compact_selected,
            "all_swings": [
                {
                    "id": row["id"],
                    "time_s": row["time_s"],
                    "label": row["label"],
                    "pose_quality": row["pose_quality"],
                    "metrics": row["metrics"],
                    "power_chain": {
                        "available": bool((row.get("power_chain") or {}).get("available")),
                        "pattern": (row.get("power_chain") or {}).get("pattern"),
                        "order_label": (row.get("power_chain") or {}).get("order_label"),
                    } if row.get("power_chain") else {},
                    "issues": row.get("issues") or [],
                }
                for row in rows
            ],
        }
        _write_json(pack_dir / "analysis_data.json", analysis_data, compact=True)
        _write_json(pack_dir / "training_history.json", {
            "current_session_id": session_dir.name,
            "recent_same_stroke": recent_rows,
            "previous_ai_priorities": history_profile.get("previous_ai_priorities") or [],
        }, compact=True)
        _write_json(pack_dir / "personal_profile.json", profile, compact=True)
        _write_json(pack_dir / "response_schema.json", RESPONSE_SCHEMA, compact=True)
        (pack_dir / "gpt_prompt.txt").write_text(prompt, encoding="utf-8")
        (pack_dir / "README.txt").write_text(
            "GPT 深度教练分析包\n\n"
            "1. 在支持视频理解的 GPT 中新建对话。\n"
            "2. 上传 01_selected_clips.mp4；需要看细节时再上传 02_selected_slow.mp4。\n"
            "3. 上传 analysis_data.json、training_history.json、personal_profile.json、manifest.json、response_schema.json，\n"
            "   也可以直接上传整个 gpt_coach_pack.zip（若当前 GPT 支持压缩包）。\n"
            "4. 复制 gpt_prompt.txt 的内容粘贴给 GPT。\n"
            "5. 把 GPT 返回的 JSON 粘贴回本地工作台的「GPT 深度教练」区域并导入。\n",
            encoding="utf-8",
        )
        zip_path = temp_root / PACK_ZIP
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(pack_dir.rglob("*")):
                if not path.is_file():
                    continue
                relative = path.relative_to(pack_dir)
                compression = zipfile.ZIP_STORED if path.suffix.lower() in (".mp4", ".jpg", ".jpeg", ".png") else zipfile.ZIP_DEFLATED
                archive.write(path, (Path(PACK_DIR) / relative).as_posix(), compress_type=compression)
        final_dir = session_dir / PACK_DIR
        final_zip = session_dir / PACK_ZIP
        backup_dir = None
        if final_dir.exists():
            backup_dir = session_dir / f".old-gpt-pack-{os.getpid()}"
            shutil.rmtree(backup_dir, ignore_errors=True)
            final_dir.rename(backup_dir)
        try:
            pack_dir.rename(final_dir)
            zip_path.replace(final_zip)
        except Exception:
            if backup_dir and backup_dir.exists() and not final_dir.exists():
                backup_dir.rename(final_dir)
            raise
        finally:
            if backup_dir and backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)
        meta = {
            "version": VERSION,
            "generated_at": manifest["generated_at"],
            "zip_name": PACK_ZIP,
            "zip_bytes": final_zip.stat().st_size,
            "folder": PACK_DIR,
            "clip_count": len(selected),
            "total_swings": len(rows),
            "selected_ball_ids": [item["id"] for item in selected],
            "clips": manifest["clips"],
            "keyframe_count": keyframe_count,
            "has_slow_motion": True,
            "prompt_file": "gpt_prompt.txt",
        }
        _write_json(session_dir / PACK_META, meta)
        return meta
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def _status_from_score(score):
    if score is None:
        return "unknown"
    if score >= 80:
        return "good"
    if score >= 60:
        return "info"
    return "watch"


def _normalize_timestamps(value):
    items = value if isinstance(value, list) else ([value] if value is not None else [])
    result = []
    for item in items:
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            number = _number(item)
            if number is not None and number >= 0:
                result.append(round(number, 3))
            continue
        text = str(item or "").strip()
        mmss = re.search(r"(\d+):(\d{1,2}(?:\.\d+)?)", text)
        if mmss:
            seconds = int(mmss.group(1)) * 60.0 + float(mmss.group(2))
            result.append(round(seconds, 3))
            continue
        match = re.search(r"-?\d+(?:\.\d+)?", text)
        if match:
            val = float(match.group(0))
            if val >= 0:
                result.append(round(val, 3))
    return result[:6]


def _normalize_ball_ids(value):
    items = value if isinstance(value, list) else ([value] if value is not None else [])
    result = []
    for item in items:
        match = re.search(r"\d+", str(item or ""))
        if match:
            result.append(int(match.group(0)))
    return result[:6]


def normalize_review(data, model=""):
    data = data if isinstance(data, dict) else {}
    summary = str(data.get("summary") or data.get("overall_summary") or "").strip()
    overall_score = None
    for key in ("overall_score", "score", "total_score"):
        number = _number(data.get(key))
        if number is not None:
            overall_score = round(max(0.0, min(100.0, number)), 1)
            break
    dimensions = []
    raw_dims = data.get("dimensions") or []
    if isinstance(raw_dims, dict):
        raw_dims = [{"name": key, "score": value} for key, value in raw_dims.items()]
    if isinstance(raw_dims, list):
        for item in raw_dims[:10]:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("label") or item.get("title") or "").strip()
            if not name:
                continue
            score = _number(item.get("score", item.get("value")))
            if score is not None:
                score = round(max(0.0, min(100.0, score)), 1)
            status = str(item.get("status") or "").lower()
            if status not in ("good", "watch", "info", "unknown"):
                status = _status_from_score(score)
            dimensions.append({
                "name": name,
                "score": score,
                "status": status,
                "evidence": str(item.get("evidence") or item.get("comment") or "").strip(),
            })
    priorities = []
    for item in (data.get("priorities") or data.get("issues") or [])[:6]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("name") or "").strip()
        if not title:
            continue
        severity = str(item.get("severity") or "").lower()
        if severity not in ("high", "medium", "low"):
            severity = "high" if not priorities else "medium"
        priorities.append({
            "title": title,
            "severity": severity,
            "ball_ids": _normalize_ball_ids(item.get("ball_ids")),
            "timestamps": _normalize_timestamps(item.get("timestamps") or item.get("times")),
            "evidence": str(item.get("evidence") or "").strip(),
            "why": str(item.get("why") or item.get("cause") or "").strip(),
            "drill": str(item.get("drill") or "").strip(),
            "cue": str(item.get("cue") or "").strip(),
            "target": str(item.get("target") or item.get("checkpoint") or "").strip(),
        })
    swing_notes = []
    for item in (data.get("swing_notes") or [])[:12]:
        if not isinstance(item, dict):
            continue
        ball_ids = _normalize_ball_ids(item.get("ball_id", item.get("ball_ids")))
        times = _normalize_timestamps(item.get("time_s", item.get("timestamps")))
        observation = str(item.get("observation") or item.get("note") or "").strip()
        suggestion = str(item.get("suggestion") or "").strip()
        if not (ball_ids or times or observation):
            continue
        swing_notes.append({
            "ball_id": ball_ids[0] if ball_ids else None,
            "time_s": times[0] if times else None,
            "observation": observation,
            "suggestion": suggestion,
        })
    plan = []
    for item in (data.get("training_plan") or [])[:5]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        detail = str(item.get("detail") or "").strip()
        if not (title or detail):
            continue
        plan.append({
            "title": title or "训练项",
            "detail": detail,
            "dose": str(item.get("dose") or "").strip(),
        })
    confidence = str(data.get("confidence") or "low").lower()
    if confidence not in ("low", "medium", "high"):
        confidence = "low"
    review = {
        "available": True,
        "model": str(model or data.get("model") or "GPT 深度复盘").strip(),
        "imported_at": datetime.now().isoformat(timespec="seconds"),
        "summary": summary,
        "overall_score": overall_score,
        "confidence": confidence,
        "strengths": _strings(data.get("strengths"), 5),
        "dimensions": dimensions,
        "priorities": priorities,
        "swing_notes": swing_notes,
        "training_plan": plan,
        "checkpoints": _strings(data.get("checkpoints"), 6),
        "limitations": _strings(data.get("limitations"), 5),
        "disclaimer": "GPT 深度复盘来自多模态模型对视频与本地数据的推断，可能存在识别误差。请结合原视频、个人感受和教练意见确认。",
    }
    if not (review["summary"] or review["priorities"] or review["dimensions"] or review["training_plan"]):
        raise ValueError("GPT 复盘结果缺少 summary、dimensions、priorities 或 training_plan，无法导入。")
    return review


def import_review(session_dir, text, model=""):
    session_dir = Path(session_dir)
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("请粘贴 GPT 返回的 JSON，或选择 JSON 文件。")
    if len(raw) > 2_000_000:
        raise ValueError("GPT 复盘文本过大，请只粘贴最终的 JSON 结果。")
    parsed = _extract_json(raw)
    review = normalize_review(parsed, model=model)
    _write_json(session_dir / REVIEW_FILE, review)
    (session_dir / REVIEW_RAW_FILE).write_text(raw + "\n", encoding="utf-8")
    return review

