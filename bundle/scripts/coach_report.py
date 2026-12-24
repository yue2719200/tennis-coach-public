"""Persist coaching reports and package selected evidence for AI review."""

from datetime import datetime
from html import escape
import json
import math
import os
from pathlib import Path
import uuid
import zipfile

import coaching

VERSION = coaching.VERSION
VIDEO_SUFFIXES = (".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm")


def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def find_video(session_dir):
    for path in sorted(Path(session_dir).glob("source.*")):
        if path.suffix.lower() in VIDEO_SUFFIXES:
            return path
    return None


def build_session_payload(session_dir, meta=None):
    session_dir = Path(session_dir)
    analysis = _read_json(session_dir / "analysis.json")
    if not analysis:
        raise FileNotFoundError("analysis.json 尚未生成")
    stored_meta = _read_json(session_dir / "session_meta.json", {}) or {}
    merged_meta = {**stored_meta, **(meta or {})}
    video = find_video(session_dir)
    merged_meta.setdefault("video_name", (analysis.get("video") or {}).get("file") or (video.name if video else "训练视频"))
    merged_meta.setdefault("created_at", datetime.fromtimestamp(session_dir.stat().st_mtime).isoformat(timespec="seconds"))
    notes = coaching.build_coaching(analysis, merged_meta)
    summary = {
        "id": session_dir.name,
        "training_date": merged_meta.get("training_date") or str(notes["created_at"])[:10],
        "created_at": notes["created_at"],
        "video_name": notes["video_name"],
        "stroke": notes["stroke"],
        "stroke_label": notes["stroke_label"],
        "stroke_source": notes.get("stroke_source") or "auto",
        "scene": notes.get("scene") or "unspecified",
        "scene_label": notes.get("scene_label") or "未分类",
        "racket_hand": notes["racket_hand"],
        "racket_hand_label": notes["racket_hand_label"],
        "total_swings": notes["total_swings"],
        "detailed_swings": notes["detailed_swings"],
        "valid_swings": notes["valid_swings"],
        "coverage": notes["coverage"],
        "pose_detection_rate": notes["pose_detection_rate"],
        "score": notes["score"],
        "score_label": notes["score_label"],
        "confidence": notes["confidence"],
        "confidence_label": notes["confidence_label"],
        "summary": notes["summary"],
        "top_issue": notes["issues"][0]["title"] if notes["issues"] else "保持动作稳定",
        "power_chain_status": (notes.get("power_chain") or {}).get("status") or "unknown",
        "power_chain_order": (notes.get("power_chain") or {}).get("order_label") or "",
        "duration_s": (analysis.get("video") or {}).get("duration_s"),
        "fps": (analysis.get("video") or {}).get("fps"),
        "has_video": bool(video),
        "source_archived": bool(merged_meta.get("source_archived")),
        "source_file": video.name if video else None,
        "has_tracking": (session_dir / "tracking.json").is_file(),
        "legacy": False,
    }
    gpt_review = _read_json(session_dir / "gpt_review.json")
    if isinstance(gpt_review, dict) and gpt_review.get("available"):
        summary["ai_review_score"] = gpt_review.get("overall_score")
        priorities = gpt_review.get("priorities") or []
        summary["ai_review_top_issue"] = (
            priorities[0].get("title") if priorities and isinstance(priorities[0], dict) else ""
        )
        summary["ai_review_updated_at"] = gpt_review.get("imported_at")
    return {"version": VERSION, "summary": summary, "coaching": notes, "meta": merged_meta}


def _safe_float(value):
    try:
        v = float(value)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _compact_tracking(tracking):
    if not isinstance(tracking, dict):
        return {}
    samples = tracking.get("samples")
    if not isinstance(samples, list):
        return tracking
    out = []
    for s in samples:
        if not isinstance(s, dict):
            continue
        pose = s.get("pose")
        if not isinstance(pose, list):
            continue
        compact_pose = [
            [round(float(pt[0]), 3), round(float(pt[1]), 3), round(float(pt[2]), 2)]
            if isinstance(pt, list) and len(pt) >= 3 and float(pt[2]) >= 0.25 else [0, 0, 0]
            for pt in pose
        ]
        out.append({"t": round(float(s.get("t") or 0), 3), "pose": compact_pose})
    return {"fps": tracking.get("fps"), "samples": out}


def _render_footwork_html(foot):
    if not isinstance(foot, dict) or not foot.get("available"):
        return ""
    recovery = f"{foot['center_return_time_s']} 秒" if foot.get("center_return_time_s") is not None else "—"
    lat = foot.get("lateral_share") or {}
    return f"""<section class="section panel">
      <div class="section-title"><h2>跑动与步法估算</h2><span class="pill">单机位脚踝投影 · 覆盖率 {round(float(foot.get('coverage') or 0)*100)}%</span></div>
      <div class="stats">
        <div class="stat"><b>{escape(str(foot.get('distance_m', '—')))} m</b><small>估算跑动距离</small></div>
        <div class="stat"><b>{escape(str(foot.get('average_speed_kmh', '—')))} km/h</b><small>移动均速（峰值 {escape(str(foot.get('peak_speed_kmh', '—')))}）</small></div>
        <div class="stat"><b>{escape(recovery)}</b><small>边路击球回中估算</small></div>
      </div>
      <p class="hint">左右分布：左 {lat.get('left',0)}% / 中 {lat.get('center',0)}% / 右 {lat.get('right',0)}%。{escape(str(foot.get('note') or ''))}</p>
    </section>"""


GPT_REPORT_CSS = """
.gpt-panel{border-color:#4b6a3d;background:linear-gradient(145deg,rgba(25,48,38,.96),rgba(13,27,23,.96))}
.gpt-summary{font-size:16px;color:#eef8dd;line-height:1.8}
.gpt-chips{display:flex;flex-wrap:wrap;gap:7px;margin:10px 0 4px}
.gpt-chip{border:1px solid #3d5d4a;border-radius:999px;padding:4px 9px;color:#cfe2d3;font-size:11px}
.gpt-chip.good{border-color:#6f9b3e;color:var(--lime)}
.gpt-chip.watch{border-color:#a67c2e;color:#ffd166}
.gpt-chip.info{border-color:#3f7398;color:var(--blue)}
.gpt-subhead{margin:20px 0 10px;font-size:14px;color:var(--lime);letter-spacing:.08em}
.gpt-priority-meta{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.gpt-note{border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:8px 0;background:rgba(13,28,24,.72);font-size:13px}
.gpt-note b{color:var(--lime)}
"""


def _render_gpt_review_html(review):
    if not isinstance(review, dict) or not review.get("available"):
        return ""
    score = review.get("overall_score")
    score_text = f"{score:g} / 100" if isinstance(score, (int, float)) else "—"
    confidence = {"low": "置信度低", "medium": "置信度中", "high": "置信度高"}.get(
        str(review.get("confidence") or "low"), "置信度低"
    )
    strengths = "".join(
        f'<span class="gpt-chip good">✓ {escape(str(item))}</span>'
        for item in (review.get("strengths") or [])
    )
    dims = []
    status_names = {"good": "表现较稳", "watch": "建议关注", "info": "观察提示", "unknown": "数据不足"}
    for dim in review.get("dimensions") or []:
        if not isinstance(dim, dict):
            continue
        dim_score = dim.get("score")
        dim_score_text = f"{dim_score:g}" if isinstance(dim_score, (int, float)) else "—"
        status = str(dim.get("status") or "unknown")
        dims.append(f"""<div class="dim {escape(status)}">
          <div class="dim-top"><span>{escape(str(dim.get('name') or ''))}</span><b>{escape(status_names.get(status, status))}</b></div>
          <div class="dim-value">{escape(dim_score_text)}<small>/ 100</small></div>
          <p>{escape(str(dim.get('evidence') or ''))}</p>
        </div>""")
    dims_block = f'<div class="dims">{"".join(dims)}</div>' if dims else ""
    priorities = []
    for item in review.get("priorities") or []:
        if not isinstance(item, dict):
            continue
        severity = str(item.get("severity") or "medium")
        if severity not in ("high", "medium", "low"):
            severity = "medium"
        jumps = "".join(
            f'<button class="jump" data-time="{float(ts):.3f}">跳到 {float(ts):.1f}s</button>'
            for ts in (item.get("timestamps") or []) if isinstance(ts, (int, float))
        )
        ball_text = "、".join(f"第 {ball} 球" for ball in (item.get("ball_ids") or []))
        meta = []
        if ball_text:
            meta.append(f"<span>{escape(ball_text)}</span>")
        if jumps:
            meta.append(f'<span class="jump-row">{jumps}</span>')
        drill = ""
        if item.get("drill"):
            drill = (
                f'<div class="drill"><strong>怎么练</strong><p>{escape(str(item.get("drill")))}</p>'
                + (f'<em>动作提示：{escape(str(item.get("cue")))}</em>' if item.get("cue") else "")
                + "</div>"
            )
        target = f'<p class="target"><strong>复测看什么：</strong>{escape(str(item.get("target")))}</p>' if item.get("target") else ""
        priorities.append(f"""<article class="issue {escape(severity)}">
          <div class="issue-head"><span class="dot"></span><h3>{escape(str(item.get('title') or ''))}</h3><span class="severity">{escape({'high':'优先','medium':'关注','low':'提示'}.get(severity, severity))}</span></div>
          {f'<div class="gpt-priority-meta">{"".join(meta)}</div>' if meta else ''}
          {f'<p class="evidence">{escape(str(item.get("evidence")))}</p>' if item.get("evidence") else ''}
          {f'<p><strong>可能原因：</strong>{escape(str(item.get("why")))}</p>' if item.get("why") else ''}
          {drill}
          {target}
        </article>""")
    priorities_block = f'<div class="issues">{"".join(priorities)}</div>' if priorities else ""
    swing_notes = []
    for item in review.get("swing_notes") or []:
        if not isinstance(item, dict):
            continue
        title_parts = []
        if item.get("ball_id") is not None:
            title_parts.append(f"第 {item.get('ball_id')} 球")
        ts_val = _safe_float(item.get("time_s"))
        if ts_val is not None:
            title_parts.append(f"{ts_val:.1f}s")
        title = " · ".join(title_parts)
        body = " ".join(
            str(part) for part in (item.get("observation"), item.get("suggestion")) if part
        )
        if title or body:
            swing_notes.append(f'<div class="gpt-note"><b>{escape(title or "逐球观察")}</b><p>{escape(body)}</p></div>')
    notes_block = f'<h3 class="gpt-subhead">逐球观察</h3>{"".join(swing_notes)}' if swing_notes else ""
    plan_items = []
    for index, item in enumerate(review.get("training_plan") or [], 1):
        if not isinstance(item, dict):
            continue
        plan_items.append(
            f'<li><span class="plan-no">{index:02d}</span><div><strong>{escape(str(item.get("title") or "训练项"))}</strong>'
            f'<p>{escape(str(item.get("detail") or ""))}</p><small>{escape(str(item.get("dose") or ""))}</small></div></li>'
        )
    plan_block = f'<h3 class="gpt-subhead">GPT 训练计划</h3><ol class="plan">{"".join(plan_items)}</ol>' if plan_items else ""
    checks = "".join(f"<li>{escape(str(item))}</li>" for item in (review.get("checkpoints") or []))
    checks_block = f'<h3 class="gpt-subhead">下次复测</h3><ul>{checks}</ul>' if checks else ""
    limitations = "".join(f"<li>{escape(str(item))}</li>" for item in (review.get("limitations") or []))
    limits_block = f'<p class="gpt-note"><b>局限与待确认</b></p><ul>{limitations}</ul>' if limitations else ""
    summary = review.get("summary") or ""
    return f"""<section class="section panel gpt-panel">
      <div class="section-title"><h2>GPT 深度教练复盘</h2><span class="pill">{escape(str(review.get('model') or 'GPT 深度复盘'))} · {escape(confidence)}</span></div>
      <p class="gpt-summary">{escape(str(summary))}</p>
      <div class="gpt-chips"><span class="gpt-chip">AI 评分 {escape(score_text)}</span><span class="gpt-chip">导入 {escape(str(review.get('imported_at') or '').replace('T', ' '))}</span>{strengths}</div>
      {dims_block}
      {f'<h3 class="gpt-subhead">优先纠正项</h3>{priorities_block}' if priorities_block else ''}
      {notes_block}
      {plan_block}
      {checks_block}
      {limits_block}
      <p class="hint">{escape(str(review.get('disclaimer') or ''))}</p>
    </section>"""


def render_report_html(session_dir, payload):
    session_dir = Path(session_dir)
    analysis = _read_json(session_dir / "analysis.json", {}) or {}
    summary = payload["summary"]
    notes = payload["coaching"]
    video = find_video(session_dir)
    tracking = _read_json(session_dir / "tracking.json") if (session_dir / "tracking.json").is_file() else None
    score = notes.get("score")
    score_text = str(score) if score is not None else "—"
    pct = int(score or 0)
    issue_cards = []
    for issue in notes.get("issues", []):
        swing_links = ""
        if issue.get("swings") and video:
            swing_links = '<div class="jump-row">' + "".join(
                f'<button class="jump" data-time="{_safe_float(next((s.get("time_s") for s in notes["swings"] if s.get("id") == sid), 0)) or 0:.3f}">第 {escape(str(sid))} 球</button>'
                for sid in issue["swings"][:4]
            ) + "</div>"
        issue_cards.append(f"""
        <article class="issue {escape(issue['severity'])}">
          <div class="issue-head"><span class="dot"></span><h3>{escape(issue['title'])}</h3><span class="severity">{escape({'high':'优先','medium':'关注','low':'提示'}.get(issue['severity'], issue['severity']))}</span></div>
          <p class="evidence">{escape(issue['evidence'])}</p>
          <p><strong>为什么：</strong>{escape(issue['why'])}</p>
          <div class="drill"><strong>怎么练</strong><p>{escape(issue['drill'])}</p><em>动作提示：{escape(issue['cue'])}</em></div>
          <p class="target"><strong>复测看什么：</strong>{escape(issue['target'])}</p>
          {swing_links}
        </article>""")
    if not issue_cards:
        issue_cards.append('<article class="issue good"><div class="issue-head"><span class="dot"></span><h3>本次没有触发明显风险规则</h3></div><p>继续保持动作稳定，并在相同机位下积累 8–10 球样本，方便比较趋势。</p></article>')
    dim_rows = []
    status_names = {"good": "表现较稳", "watch": "建议关注", "info": "节奏提示", "unknown": "数据不足"}
    for dim in notes.get("dimensions", []):
        dim_rows.append(f"""
        <div class="dim {escape(dim['status'])}">
          <div class="dim-top"><span>{escape(dim['label'])}</span><b>{escape(status_names.get(dim['status'], dim['status']))}</b></div>
          <div class="dim-value">{escape(str(dim.get('value') if dim.get('value') is not None else '—'))}<small>{escape(dim.get('unit') or '')}</small></div>
          <p>{escape(dim['evidence'])}</p>
          <small>{escape(dim['target'])}</small>
        </div>""")
    plan_items = []
    for i, item in enumerate(notes.get("training_plan", []), 1):
        plan_items.append(f'<li><span class="plan-no">{i:02d}</span><div><strong>{escape(item["title"])}</strong><p>{escape(item["detail"])}</p><small>{escape(item["dose"])}</small></div></li>')
    power_chain = notes.get("power_chain") or {}
    if power_chain.get("available"):
        window = power_chain.get("window_s") or [-0.55, 0.20]
        span = max(float(window[1]) - float(window[0]), 1e-3)
        contact_pos = max(0.0, min(100.0, (0.0 - float(window[0])) / span * 100.0))
        pc_rows = []
        for seg in power_chain.get("segments") or []:
            peak_time = seg.get("peak_time_s")
            position = 0.0 if peak_time is None else max(
                0.0, min(100.0, (float(peak_time) - float(window[0])) / span * 100.0)
            )
            relative = seg.get("relative_ms")
            relative_text = "—" if relative is None else f"{int(relative):+d} ms"
            pc_rows.append(f"""<div class="pc-row">
              <div class="pc-name"><b>{escape(seg['label'])}</b><small>{escape(relative_text)}</small></div>
              <div class="pc-rail"><i class="pc-contact" style="left:{contact_pos:.1f}%"></i><i class="pc-dot" style="left:{position:.1f}%"></i></div>
              <div class="pc-value">{escape(str(seg.get('peak', '—')))}<small>{escape(seg.get('unit') or '')}</small></div>
            </div>""")
        power_chain_block = f"""
        <section class="section panel power-panel">
          <div class="section-title"><h2>动力链时序</h2><span class="pill">单机位代理 · 环节顺接 {escape(str(power_chain.get('matched', 0)))}/{escape(str(power_chain.get('pair_total', 4)))}</span></div>
          <p class="pc-headline">{escape(power_chain.get('headline') or '')}</p>
          <p class="hint">{escape(power_chain.get('evidence') or '')}</p>
          <div class="pc-axis"><div></div><div class="pc-axis-rail"><span class="pc-axis-start">{int(float(window[0])*1000):+d} ms</span><span class="pc-axis-zero" style="left:{contact_pos:.1f}%">触球 0 ms</span><span class="pc-axis-end">{int(float(window[1])*1000):+d} ms</span></div><div></div></div>
          <div class="pc-list">{''.join(pc_rows)}</div>
          <p class="hint"><strong>动作提示：</strong>{escape(power_chain.get('cue') or '')}　{escape(power_chain.get('note') or '')}</p>
        </section>"""
    else:
        power_chain_block = f"""
        <section class="section panel power-panel">
          <div class="section-title"><h2>动力链时序</h2><span class="pill">单机位姿态代理指标</span></div>
          <p class="empty">{escape(power_chain.get('reason') or '暂无动力链时序数据。')}</p>
          <p class="hint">{escape(power_chain.get('note') or '')}</p>
        </section>"""
    gpt_block = _render_gpt_review_html(_read_json(session_dir / "gpt_review.json"))
    footwork_block = _render_footwork_html(_read_json(session_dir / "footwork.json"))
    swing_labels = {
        row.get("id"): row.get("label")
        for row in notes.get("swings", [])
        if isinstance(row, dict)
    }
    swing_cards = []
    for swing in analysis.get("swings", []):
        sid_safe = escape(str(swing.get("id")))
        strip = swing.get("strip") or f"strip_s{int(swing.get('id', 0)):02d}.jpg"
        m = swing.get("metrics") or {}
        pc = swing.get("power_chain") or {}
        pc_chip = f'<span>发力顺序 {escape(pc.get("order_label") or "")}</span>' if pc.get("available") else ""
        swing_cards.append(f"""
        <article class="swing-card">
          <div class="swing-head"><h3>第 {sid_safe} 球 · {(_safe_float(swing.get('time_s')) or 0):.1f}s</h3><span>{escape(swing_labels.get(swing.get('id')) or coaching.STROKE_LABELS.get(swing.get('guess'), swing.get('guess') or '待确认'))} · 姿态质量 {(_safe_float(swing.get('pose_quality')) or 0):.2f}</span></div>
          <img src="{escape(strip)}" alt="第 {sid_safe} 球动作分解">
          <div class="mini-metrics"><span>肘角 {escape(str(m.get('elbow_angle_contact', '—')))}°</span><span>持拍侧膝角 {escape(str(m.get('knee_min_hitting_side', '—')))}°</span><span>髋肩分离 {escape(str(m.get('hip_shoulder_separation_max', '—')))}°</span><span>击球伸展 {escape(str(m.get('contact_body_distance', m.get('contact_side_reach', '—'))))}</span>{pc_chip}</div>
        </article>""")
    if not swing_cards:
        swing_cards.append('<p class="empty">本次没有生成可展示的挥拍分解图。请调整拍摄距离、光线或框选范围后重试。</p>')
    video_block = ""
    if video:
        video_block = f"""
        <section class="panel video-panel">
          <div class="section-title"><h2>原片骨骼回放</h2><label><input type="checkbox" id="showPose" checked> 显示骨骼</label></div>
          <div class="stage"><video id="player" controls playsinline preload="metadata" src="{ 'playback.mp4' if (session_dir / 'playback.mp4').is_file() else escape(video.name) }"></video><canvas id="poseCanvas"></canvas></div>
          <p class="hint">拖动进度条查看每一帧；骨骼来自扫描阶段的估计关键点，可能比原视频帧率低，画面中只作动作观察参考。</p>
        </section>"""
    tracking_json = json.dumps(_compact_tracking(tracking), ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    hand = analysis.get("racket_hand") or "right"
    hand_json = json.dumps(hand).replace("</", "<\\/")
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>网球训练复盘 · {escape(summary['video_name'])}</title>
<style>
:root{{--bg:#0a1110;--panel:#11211d;--line:#29423a;--text:#f2f7ef;--muted:#9bb3aa;--muted-2:#7f9a90;--lime:#d7ff64;--mint:#79e4c1;--coral:#ff9270;--blue:#7cc4ff}}
*{{box-sizing:border-box}}body{{margin:0;background:radial-gradient(1200px 600px at 85% -10%,#1b3a2e 0,transparent 55%),var(--bg);color:var(--text);font:15px/1.7 'Segoe UI','Microsoft YaHei UI',sans-serif}}
.wrap{{max-width:1180px;margin:auto;padding:38px 24px 64px}}a{{color:var(--lime)}}header{{display:flex;justify-content:space-between;gap:18px;align-items:flex-start;margin-bottom:26px}}.brand{{color:var(--lime);font-weight:800;letter-spacing:.18em;font-size:12px}}h1{{font-size:clamp(26px,4vw,42px);line-height:1.2;margin:10px 0}}h2{{margin:0;font-size:19px}}h3{{margin:0;font-size:17px}}p{{margin:7px 0}}.sub{{color:var(--muted);margin:0}}.badges{{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}}.badge,.pill{{border:1px solid var(--line);border-radius:999px;padding:5px 11px;color:var(--muted);font-size:12px;white-space:nowrap}}.badge.lime{{border-color:#799d30;color:var(--lime)}}.hero{{display:grid;grid-template-columns:1.5fr 1fr;gap:18px;margin-bottom:20px}}.panel{{background:linear-gradient(145deg,rgba(22,45,38,.92),rgba(14,28,25,.95));border:1px solid var(--line);border-radius:20px;padding:22px}}.score-box{{display:flex;gap:18px;align-items:center}}.ring{{width:116px;height:116px;flex:0 0 auto;border-radius:50%;display:grid;place-items:center;background:conic-gradient(var(--lime) {pct}%,#233a32 0);position:relative}}.ring:before{{content:"";position:absolute;inset:8px;border-radius:50%;background:#10221d}}.ring div{{position:relative;text-align:center}}.ring b{{font-size:31px;display:block;line-height:1}}.ring small{{font-size:11px;color:var(--muted)}}.stats{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:16px}}.stat{{border-top:1px solid var(--line);padding-top:10px}}.stat b{{display:block;font-size:20px;color:var(--lime)}}.stat small{{color:var(--muted)}}.section-title{{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:14px}}.section-title label{{color:var(--muted);font-size:13px}}.stage{{position:relative;width:fit-content;max-width:100%;margin:0 auto;background:#07100e;border-radius:12px;overflow:hidden;line-height:0}}.stage video{{width:auto;max-width:100%;max-height:640px;display:block;background:#07100e}}.stage canvas{{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}}.hint{{color:var(--muted);font-size:12px;margin:10px 0 0}}.issues{{display:grid;gap:14px}}.issue{{border:1px solid var(--line);border-left:3px solid var(--blue);border-radius:14px;padding:18px 20px;background:rgba(15,30,26,.8)}}.issue.high{{border-left-color:var(--coral)}}.issue.medium{{border-left-color:#ffd166}}.issue.low{{border-left-color:var(--blue)}}.issue.good{{border-left-color:var(--lime)}}.issue-head{{display:flex;align-items:center;gap:9px}}.dot{{width:8px;height:8px;border-radius:50%;background:var(--blue)}}.high .dot{{background:var(--coral)}}.medium .dot{{background:#ffd166}}.good .dot{{background:var(--lime)}}.severity{{margin-left:auto;font-size:12px;color:var(--muted)}}.evidence{{color:#dce9e1}}.drill{{background:#0d1c18;border:1px solid #264139;border-radius:10px;padding:12px 14px;margin:10px 0}}.drill em{{color:var(--lime);font-style:normal;font-size:13px}}.target{{color:var(--muted)}}.jump-row{{display:flex;gap:8px;flex-wrap:wrap}}.jump{{background:#173127;color:var(--lime);border:1px solid #426543;border-radius:999px;padding:5px 11px;cursor:pointer}}.dims{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}}.dim{{border:1px solid var(--line);border-radius:14px;padding:15px;background:rgba(15,30,26,.75)}}.dim-top{{display:flex;justify-content:space-between;color:var(--muted);font-size:13px}}.dim-top b{{color:var(--mint);font-weight:600}}.dim.watch .dim-top b{{color:#ffd166}}.dim.unknown .dim-top b{{color:var(--muted)}}.dim-value{{font-size:25px;font-weight:700;margin:7px 0}}.dim-value small{{font-size:11px;color:var(--muted);font-weight:400;margin-left:5px}}.dim p{{font-size:13px;color:#d7e6dd}}.dim>small{{font-size:12px;color:var(--muted)}}.plan{{list-style:none;padding:0;margin:0;display:grid;gap:12px}}.plan li{{display:flex;gap:13px;border-bottom:1px solid var(--line);padding-bottom:12px}}.plan li:last-child{{border:0;padding-bottom:0}}.plan-no{{color:var(--lime);font-weight:800;font-size:18px}}.plan small{{color:var(--muted)}}.swings{{display:grid;grid-template-columns:repeat(2,1fr);gap:15px}}.swing-card{{border:1px solid var(--line);border-radius:14px;padding:12px;background:#0d1c18}}.swing-head{{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:8px}}.swing-head span{{font-size:12px;color:var(--muted)}}.swing-card img{{width:100%;border-radius:8px;display:block}}.mini-metrics{{display:flex;flex-wrap:wrap;gap:6px;margin-top:9px}}.mini-metrics span{{font-size:11px;color:var(--muted);border:1px solid var(--line);border-radius:6px;padding:3px 6px}}.section{{margin-top:22px}}.disclaimer{{color:var(--muted);font-size:12px;border-top:1px solid var(--line);padding-top:18px;margin-top:26px}}@media(max-width:850px){{.hero{{grid-template-columns:1fr}}.dims{{grid-template-columns:repeat(2,1fr)}}.swings{{grid-template-columns:1fr}}}}@media(max-width:520px){{.wrap{{padding:24px 14px 44px}}.dims{{grid-template-columns:1fr}}.stats{{grid-template-columns:repeat(2,1fr)}}.panel{{padding:16px}}}}
</style><style>
.pc-headline{{font-size:17px;color:#eaf7dd;margin:0 0 6px}}.pc-axis{{display:grid;grid-template-columns:118px minmax(0,1fr) 130px;gap:10px;padding:0 12px;color:var(--muted-2);font-size:11px;margin:18px 0 6px}}.pc-axis-rail{{position:relative;height:18px;display:flex;justify-content:space-between;align-items:center}}.pc-axis-zero{{position:absolute;top:0;transform:translateX(-50%);color:var(--lime);white-space:nowrap}}.pc-list{{display:grid;gap:8px}}.pc-row{{display:grid;grid-template-columns:118px minmax(0,1fr) 130px;gap:10px;align-items:center;border:1px solid var(--line);border-radius:12px;padding:10px 12px;background:rgba(13,28,24,.78)}}.pc-name b{{display:block;font-size:13px}}.pc-name small,.pc-value small{{color:var(--muted);font-size:10px;margin-left:4px}}.pc-value{{text-align:right;font-weight:700;color:var(--lime);font-variant-numeric:tabular-nums}}.pc-rail{{position:relative;height:22px;border-radius:999px;background:linear-gradient(90deg,#102b23,#19382d);border:1px solid #28483d}}.pc-contact{{position:absolute;top:-5px;bottom:-5px;width:1px;background:rgba(255,255,255,.38)}}.pc-dot{{position:absolute;top:50%;width:13px;height:13px;margin:-6.5px 0 0 -6.5px;border-radius:50%;background:var(--lime);box-shadow:0 0 0 4px rgba(215,255,100,.16),0 0 16px rgba(215,255,100,.4)}}@media(max-width:620px){{.pc-axis{{grid-template-columns:1fr;padding:0}}.pc-axis>div:first-child,.pc-axis>div:last-child{{display:none}}.pc-row{{grid-template-columns:1fr auto}}.pc-rail{{grid-column:1/-1;grid-row:2}}.pc-value{{grid-column:2;grid-row:1}}.pc-name{{grid-column:1;grid-row:1}}}}
</style><style>{GPT_REPORT_CSS}</style></head><body><div class="wrap">
<header><div><div class="brand">TENNIS COACH / LOCAL REVIEW</div><h1>{escape(summary['video_name'])}</h1><p class="sub">训练复盘 · {escape(summary['training_date'])}</p><div class="badges"><span class="badge lime">{escape(summary['stroke_label'])}</span><span class="badge">{escape(summary['racket_hand_label'])}持拍</span><span class="badge">候选 {summary['total_swings']} 球</span><span class="badge">精细 {summary.get('detailed_swings', summary['valid_swings'])} 球</span><span class="badge">有效 {summary['valid_swings']} 球</span><span class="badge">检出率 {float(summary.get('pose_detection_rate') or 0):.0%}</span></div></div><a class="pill" href="coach_brief.txt">查看文字摘要</a></header>
<section class="hero"><div class="panel"><div class="section-title"><h2>本次结论</h2><span class="pill">规则初筛 · 置信度{escape(notes['confidence_label'])}</span></div><p style="font-size:17px">{escape(notes['summary'])}</p><div class="stats"><div class="stat"><b>{summary['valid_swings']} / {summary['total_swings']}</b><small>有效 / 候选挥拍</small></div><div class="stat"><b>{float(summary.get('pose_detection_rate') or 0):.0%}</b><small>扫描姿态检出率</small></div><div class="stat"><b>{escape(summary['top_issue'])}</b><small>最优先关注</small></div></div></div><div class="panel"><div class="score-box"><div class="ring"><div><b>{score_text}</b><small>/ 100</small></div></div><div><h2>动作初筛分</h2><p class="sub">只用于同一机位、同一击球类型的前后趋势比较，不是专业教练评分。</p><p style="color:var(--muted);font-size:12px">有效样本 {summary['valid_swings']} 个 · 覆盖率 {float(summary.get('coverage') or 0):.0%}</p></div></div></div></section>
{video_block}
{power_chain_block}
{footwork_block}
{gpt_block}
<section class="section"><div class="section-title"><h2>优先建议</h2><span class="pill">按优先级排序</span></div><div class="issues">{''.join(issue_cards)}</div></section>
<section class="section"><div class="section-title"><h2>动作观察</h2><span class="pill">数值来自单目姿态估算</span></div><div class="dims">{''.join(dim_rows)}</div></section>
<section class="section panel"><div class="section-title"><h2>下一步训练计划</h2><span class="pill">下一次训练可直接照做</span></div><ol class="plan">{''.join(plan_items)}</ol></section>
<section class="section"><div class="section-title"><h2>逐球动作分解</h2><span class="pill">从左到右：准备 → 引拍 → 前挥 → 估计触球 → 延伸 → 随挥</span></div><div class="swings">{''.join(swing_cards)}</div></section>
<p class="disclaimer">{escape(notes['disclaimer'])}<br>本报告保存在你的本地记录目录。要获得更深入的技术分析，可在工作台点击「导出 AI 复盘包」，把生成的压缩包发给 AI 教练。</p>
</div><script>
window.__TRACKING__ = {tracking_json};
(function(){{
  const video=document.getElementById('player'),canvas=document.getElementById('poseCanvas');
  if(!video||!canvas)return;const ctx=canvas.getContext('2d');const tracking=window.__TRACKING__||{{}};const samples=tracking.samples||[];const hand={hand_json};
  const bones=[[11,12],[11,13],[13,15],[12,14],[14,16],[11,23],[12,24],[23,24],[23,25],[25,27],[24,26],[26,28],[27,31],[28,32],[27,29],[28,30]];
  const toggle=document.getElementById('showPose');let rafId=0;
  function nearest(t){{let lo=0,hi=samples.length-1;while(lo<hi){{const mid=(lo+hi)>>1;if(samples[mid].t<t)lo=mid+1;else hi=mid;}}if(!samples.length)return null;if(lo>0&&Math.abs(samples[lo-1].t-t)<Math.abs(samples[lo].t-t))lo--;return samples[lo];}}
  function contentRect(){{const r=video.getBoundingClientRect();const vw=video.videoWidth,vh=video.videoHeight;if(!r.width||!r.height||!vw||!vh)return null;const scale=Math.min(r.width/vw,r.height/vh);const rw=vw*scale,rh=vh*scale;return {{cw:r.width,ch:r.height,ox:(r.width-rw)/2,oy:(r.height-rh)/2,rw,rh}};}}
  function draw(){{const box=contentRect();if(!box)return;const dpr=Math.min(window.devicePixelRatio||1,2);const bw=Math.max(1,Math.round(box.cw*dpr)),bh=Math.max(1,Math.round(box.ch*dpr));if(canvas.width!==bw||canvas.height!==bh){{canvas.width=bw;canvas.height=bh;}}ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,box.cw,box.ch);if(toggle&&!toggle.checked)return;const s=nearest(video.currentTime);if(!s||Math.abs(s.t-video.currentTime)>.12)return;const p=s.pose;if(!Array.isArray(p))return;const dom=hand==='left'?[11,13,15]:[12,14,16];ctx.lineCap='round';const lw=Math.max(2,Math.min(box.rw,box.rh)/180);
    bones.forEach(([a,b])=>{{if(!p[a]||!p[b]||p[a][2]<0.3||p[b][2]<0.3)return;const x1=box.ox+p[a][0]*box.rw,y1=box.oy+p[a][1]*box.rh,x2=box.ox+p[b][0]*box.rw,y2=box.oy+p[b][1]*box.rh;ctx.lineWidth=lw+2.5;ctx.strokeStyle='rgba(8,18,15,.65)';ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();const active=dom.includes(a)&&dom.includes(b);ctx.lineWidth=lw;ctx.strokeStyle=active?'#d7ff64':'#79e4c1';ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();}});
    p.forEach((pt)=>{{if(!pt||pt[2]<0.3)return;const x=box.ox+pt[0]*box.rw,y=box.oy+pt[1]*box.rh,rad=Math.max(2.6,lw*1.2);ctx.fillStyle='rgba(8,18,15,.72)';ctx.beginPath();ctx.arc(x,y,rad+1.2,0,Math.PI*2);ctx.fill();ctx.fillStyle='#ffffff';ctx.beginPath();ctx.arc(x,y,rad,0,Math.PI*2);ctx.fill();}});}}
  function stopLoop(){{if(rafId){{cancelAnimationFrame(rafId);rafId=0;}}}}
  function loop(){{rafId=0;draw();if(!video.paused&&!video.ended)rafId=requestAnimationFrame(loop);}}
  video.addEventListener('play',()=>{{stopLoop();rafId=requestAnimationFrame(loop);}});video.addEventListener('pause',stopLoop);video.addEventListener('ended',stopLoop);video.addEventListener('seeked',draw);video.addEventListener('loadedmetadata',draw);window.addEventListener('resize',draw);if(toggle)toggle.addEventListener('change',draw);
  document.querySelectorAll('.jump').forEach(btn=>btn.addEventListener('click',()=>{{video.currentTime=parseFloat(btn.dataset.time)||0;video.pause();draw();video.scrollIntoView({{behavior:'smooth',block:'center'}});}}));
}})();
</script></body></html>"""
    (session_dir / "report.html").write_text(html, encoding="utf-8")
    (session_dir / "preview.html").write_text(html, encoding="utf-8")


def _confirmed_shots_brief(rows):
    rows = rows if isinstance(rows, list) else []
    labels = {"feed": "发球机来球", "return": "个人回球"}
    zones = ("深左", "深中", "深右", "浅左", "浅中", "浅右")
    lines = ["", "【已人工确认的球路】", "单机位透视与人工首落点估算，不等于精确测量；只统计下方已确认的球，不把自动候选直接计入。"]
    for kind in ("feed", "return"):
        group = sorted((row for row in rows if row.get("kind") == kind), key=lambda row: row.get("t1", 0))
        if not group:
            lines.append(f"- {labels[kind]}：尚无确认样本。")
            continue
        hits = sum(bool(row.get("hit")) for row in group)
        speeds = [float(row["speed"]) for row in group if row.get("speed") is not None]
        distribution = {}
        for row in group:
            zone = zones[row["zone"]] if isinstance(row.get("zone"), int) and 0 <= row["zone"] < len(zones) else "半场外/未命中"
            distribution[zone] = distribution.get(zone, 0) + 1
        line = f"- {labels[kind]}：{len(group)} 球，目标命中 {hits}/{len(group)}（{100*hits/len(group):.0f}%）。"
        if speeds:
            line += f"水平均速估算 {sum(speeds)/len(speeds):.1f} km/h。"
        line += "落区：" + "、".join(f"{zone}{count}" for zone, count in distribution.items()) + "。"
        if len(speeds) >= 6:
            difference = sum(speeds[-3:])/3 - sum(speeds[:3])/3
            line += f"末 3 球较前 3 球均速 {difference:+.1f} km/h，仅为趋势。"
        lines.append(line)
    lines += ["球路局限：手机慢动作未校正时速度会偏低；遮挡、变焦、机位移动、球场标定或落点误判会影响结果。小样本不用于判断技术等级，请结合原片与动作数据复核。"]
    return "\n".join(lines)


def generate_session(session_dir, meta=None):
    session_dir = Path(session_dir)
    payload = build_session_payload(session_dir, meta)
    court_rows = _read_json(session_dir / "court.json", []) if (session_dir / "court.json").is_file() else []
    payload["coaching"]["ai_brief"] += _confirmed_shots_brief(court_rows)
    temp = session_dir / "session.json.tmp"
    _write_json(temp, payload)
    (session_dir / "coach_brief.txt").write_text(payload["coaching"]["ai_brief"], encoding="utf-8")
    render_report_html(session_dir, payload)
    temp.replace(session_dir / "session.json")
    return payload


def export_package(session_dir, include_video=False):
    """Create a compact evidence bundle that can be handed to an AI reviewer."""
    session_dir = Path(session_dir)
    payload = _read_json(session_dir / "session.json")
    if not payload:
        payload = generate_session(session_dir)
    target = session_dir / ("ai_review_full.zip" if include_video else "ai_review_package.zip")
    temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for name in ("coach_brief.txt", "analysis.json", "session.json", "session_meta.json", "tracking.json", "court.json", "court_calibration.json", "footwork.json", "ball_candidates.json", "overview.jpg", "gpt_review.json", "gpt_review_raw.txt"):
                path = session_dir / name
                if path.is_file():
                    ctype = zipfile.ZIP_STORED if path.suffix.lower() in (".jpg", ".jpeg", ".png") else zipfile.ZIP_DEFLATED
                    z.write(path, name, compress_type=ctype)
            for path in sorted(session_dir.glob("strip_s*.jpg")):
                z.write(path, path.name, compress_type=zipfile.ZIP_STORED)
            analysis = _read_json(session_dir / "analysis.json", {}) or {}
            phase_names = ("ready", "backswing", "forward", "contact", "extension", "finish")
            for swing in analysis.get("swings", []):
                swing_dir = session_dir / str(swing.get("dir") or f"swings/s{int(swing.get('id', 0)):02d}")
                phases = swing.get("phases") or {}
                for phase in phase_names:
                    frame = phases.get(phase)
                    if frame is None:
                        continue
                    path = swing_dir / f"f{int(frame):06d}.jpg"
                    if path.is_file():
                        arc = f"keyframes/s{int(swing.get('id', 0)):02d}_{phase}_f{int(frame):06d}.jpg"
                        z.write(path, arc, compress_type=zipfile.ZIP_STORED)
            if include_video:
                video = find_video(session_dir)
                if video:
                    z.write(video, video.name, compress_type=zipfile.ZIP_STORED)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return target
