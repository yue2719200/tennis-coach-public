"""Optional OpenAI-compatible multimodal review used only by the cloud worker."""

import base64
from datetime import datetime
import io
import json
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image


def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _endpoint(base_url):
    base = str(base_url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("AI Base URL 必须以 http:// 或 https:// 开头。")
    if base.endswith("/chat/completions"):
        return base
    if base.endswith(("/v1", "/openai")):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


def _image_data(path, max_side=1080):
    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=80, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _images(session_dir, payload=None, limit=6):
    session_dir = Path(session_dir)
    candidates = [session_dir / "overview.jpg"]
    selected_strips = []
    analysis = _read_json(session_dir / "analysis.json")
    if isinstance(analysis, dict) and isinstance(payload, dict):
        try:
            import gpt_coach
            rows = gpt_coach._swing_catalog(analysis, payload.get("coaching") or {})
            for item in gpt_coach.select_swings(rows, max_clips=max(1, limit - 1)):
                strip = session_dir / f"strip_s{int(item['id']):02d}.jpg"
                if strip.is_file() and strip not in selected_strips:
                    selected_strips.append(strip)
        except Exception:
            selected_strips = []
    if not selected_strips:
        selected_strips = sorted(session_dir.glob("strip_s*.jpg"))[:max(1, limit - 1)]
    candidates += selected_strips
    images = []
    for path in candidates:
        if len(images) >= limit:
            break
        if path.is_file():
            try:
                images.append(_image_data(path))
            except Exception:
                continue
    return images


def _prompt(payload, footwork=None):
    summary = payload.get("summary") or {}
    coaching = payload.get("coaching") or {}
    lines = [
        "你是单机位网球训练复盘教练。请只根据随附图片、姿态测量和已确认数据给出可执行建议，不要诊断伤病，不要把估算角度当成精确医学结论。",
        "请返回一个 JSON 对象，不要 Markdown，不要额外解释。",
        "JSON 结构：",
        '{"summary":"两句中文总结","strengths":["最多3条"],"priorities":[{"title":"问题","evidence":"画面或数据证据","why":"原因","drill":"怎么练","cue":"一句动作提示"}],"training_plan":[{"title":"训练项","detail":"做法","dose":"组数或时长"}],"checkpoints":["下次复测看什么"],"confidence":"low|medium|high"}',
        "",
        f"视频：{summary.get('video_name') or '训练视频'}",
        f"训练场景：{summary.get('scene_label') or '未分类'}；动作分类：{summary.get('stroke_label') or '待确认'}；持拍手：{summary.get('racket_hand_label') or '自动判断'}",
        f"候选挥拍：{summary.get('total_swings')}；精细分析：{summary.get('detailed_swings')}；有效样本：{summary.get('valid_swings')}；姿态检出率：{summary.get('pose_detection_rate')}",
        f"规则初筛分：{summary.get('score')} / 100；置信度：{summary.get('confidence_label') or '较低'}",
    ]
    if coaching.get("summary"):
        lines.append("规则复盘摘要：" + str(coaching["summary"]))
    dimensions = coaching.get("dimensions") or []
    if dimensions:
        lines.append("六维测量：")
        for dim in dimensions:
            lines.append(
                f"- {dim.get('label')}：{dim.get('status')}；{dim.get('evidence')}；建议：{dim.get('target')}"
            )
    issues = coaching.get("issues") or []
    if issues:
        lines.append("规则优先建议：")
        for issue in issues[:3]:
            lines.append(f"- {issue.get('title')}：{issue.get('evidence')}。练法：{issue.get('drill')}")
    power_chain = coaching.get("power_chain") or {}
    if power_chain.get("available"):
        lines.append(
            "动力链时序（单机位姿态代理指标，只表示各环节峰值先后，不代表肌肉用力、地面反作用力或真实动力链效率）："
            f"峰值顺序 {power_chain.get('order_label')}；环节顺接 {power_chain.get('matched')}/4；"
            f"{power_chain.get('headline')} {power_chain.get('evidence')}"
        )
    elif power_chain:
        lines.append("动力链时序：暂无可用数据（" + str(power_chain.get("reason") or "样本不足") + "）。")
    if isinstance(footwork, dict) and footwork.get("available"):
        lines.append(
            f"跑动估算：距离 {footwork.get('distance_m')} 米，移动均速 {footwork.get('average_speed_kmh')} km/h，"
            f"峰值估算 {footwork.get('peak_speed_kmh')} km/h，回中时间估算 {footwork.get('center_return_time_s')} 秒。"
        )
    lines.append("请把图像可见的动作问题和上面数据结合。若图像不清或数据不足，在 confidence 中降低并在文字中说明。")
    return "\n".join(lines)


def _extract_json(text):
    text = str(text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


def _strings(value, limit=5):
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()][:limit]


def _normalize(data, model):
    data = data if isinstance(data, dict) else {}
    priorities = []
    for item in (data.get("priorities") or [])[:4]:
        if not isinstance(item, dict):
            continue
        if not (item.get("title") or item.get("drill")):
            continue
        priorities.append({
            "title": str(item.get("title") or "训练重点").strip(),
            "evidence": str(item.get("evidence") or "").strip(),
            "why": str(item.get("why") or "").strip(),
            "drill": str(item.get("drill") or "").strip(),
            "cue": str(item.get("cue") or "").strip(),
        })
    plan = []
    for item in (data.get("training_plan") or [])[:4]:
        if not isinstance(item, dict):
            continue
        if not (item.get("title") or item.get("detail")):
            continue
        plan.append({
            "title": str(item.get("title") or "训练计划").strip(),
            "detail": str(item.get("detail") or "").strip(),
            "dose": str(item.get("dose") or "").strip(),
        })
    confidence = str(data.get("confidence") or "low").lower()
    if confidence not in ("low", "medium", "high"):
        confidence = "low"
    return {
        "available": True,
        "model": model,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "summary": str(data.get("summary") or "").strip(),
        "strengths": _strings(data.get("strengths")),
        "priorities": priorities,
        "training_plan": plan,
        "checkpoints": _strings(data.get("checkpoints")),
        "confidence": confidence,
        "disclaimer": "云端 AI 复盘来自模型对关键帧和结构化测量的推断，可能存在识别误差。请结合原视频和你自己的感受确认。",
    }


def generate(session_dir, base_url="", api_key="", model="", timeout=120):
    session_dir = Path(session_dir)
    base_url = str(base_url or "").strip()
    api_key = str(api_key or "").strip()
    model = str(model or "").strip()
    if not (base_url and api_key and model):
        return {
            "available": False,
            "reason": "未配置云端 AI 教练接口。设置 TENNIS_COACH_AI_BASE、TENNIS_COACH_AI_KEY、TENNIS_COACH_AI_MODEL 后重新处理任务即可生成。",
        }
    payload = _read_json(session_dir / "session.json")
    if not isinstance(payload, dict):
        return {"available": False, "reason": "缺少 session.json，无法生成 AI 复盘。"}
    footwork = _read_json(session_dir / "footwork.json")
    content = [{"type": "text", "text": _prompt(payload, footwork)}]
    images = _images(session_dir, payload=payload)
    for image in images:
        content.append({"type": "image_url", "image_url": {"url": image}})
    body = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 1800,
        "messages": [
            {"role": "system", "content": "你是一名严谨的网球训练复盘教练。只输出合法 JSON。"},
            {"role": "user", "content": content},
        ],
    }
    try:
        endpoint = _endpoint(base_url)
    except ValueError as exc:
        return {"available": False, "reason": str(exc)}
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    retryable_codes = {429, 500, 502, 503, 504}
    last_error = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = json.loads(response.read().decode("utf-8"))
            choices = raw.get("choices") or []
            message = choices[0].get("message") if choices and isinstance(choices[0], dict) else {}
            text = message.get("content") if isinstance(message, dict) else ""
            if isinstance(text, list):
                text = "".join(str(part.get("text") or "") for part in text if isinstance(part, dict))
            parsed = _extract_json(text)
            result = _normalize(parsed, model)
            result["images_sent"] = len(images)
            return result
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            if exc.code in retryable_codes and attempt < 2:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                try:
                    delay = min(15.0, max(0.5, float(retry_after))) if retry_after else (1.5 * (2 ** attempt))
                except ValueError:
                    delay = 1.5 * (2 ** attempt)
                time.sleep(delay)
                continue
            return {"available": False, "reason": f"AI 接口返回 HTTP {exc.code}：{detail or exc.reason}"}
        except urllib.error.URLError as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(1.5 * (2 ** attempt))
                continue
            return {"available": False, "reason": f"AI 教练接口调用失败：{exc}"}
        except Exception as exc:
            return {"available": False, "reason": f"AI 教练接口调用失败：{exc}"}
    return {"available": False, "reason": f"AI 教练接口调用失败：{last_error}"}
