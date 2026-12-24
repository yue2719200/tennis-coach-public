"""Turn pose measurements into transparent, actionable tennis practice notes.

The rules here are a first-pass screen for a single-camera recording. They are
intentionally conservative: missing measurements stay unknown, and every note
keeps the measurement that triggered it.
"""

from collections import Counter
from datetime import datetime
import math
from statistics import median

import app_version

VERSION = app_version.APP_VERSION

STROKE_LABELS = {
    "random": "随机混合",
    "auto": "自动识别",
    "forehand": "正手",
    "backhand": "反手",
    "backhand_two_handed": "双手反手",
    "backhand_one_handed": "单手反手",
    "serve": "发球",
    "serve_or_overhead": "发球 / 高压",
    "soft_touch": "轻触 / 非完整挥拍",
    "unknown": "待确认",
}

STROKE_HINTS = {"forehand", "backhand", "serve", "random"}
SCENES = {"ball_machine", "court"}
SCENE_LABELS = {"ball_machine": "发球机", "court": "网球场", "unspecified": "未分类"}
POWER_CHAIN_SEGMENTS = (
    ("knee", "下肢蹬伸", "膝", "°/s"),
    ("hip", "髋部旋转", "髋", "°/s"),
    ("shoulder", "肩部旋转", "肩", "°/s"),
    ("elbow", "持拍侧肘部伸展", "肘", "°/s"),
    ("hand", "持拍手加速", "手", "躯干长/秒"),
)
POWER_CHAIN_DISCLAIMER = (
    "动力链时序来自单机位姿态估算的关节角速度与持拍手速度峰值时间，"
    "只用于观察各环节发力先后，不能测量肌肉用力、地面反作用力或动力链效率。"
)
POWER_CHAIN_WINDOW_S = (-0.55, 0.20)

DIMENSION_META = {
    "stance": ("蓄力屈膝", "下肢在击球前是否先下沉蓄力"),
    "rotation": ("转体引拍", "引拍时肩与髋的分离及肩线转动"),
    "contact": ("击球空间", "击球点是否在身体前侧并留出挥拍空间"),
    "finish": ("随挥与平衡", "随挥是否完整、击球时躯干是否稳定"),
    "head": ("头部稳定", "击球前后头部是否保持相对稳定"),
    "rhythm": ("引拍节奏", "引拍结束到估计触球的时间间隔"),
}

ISSUE_LIBRARY = {
    "stance": {
        "title": "击球前屈膝蓄力偏少",
        "why": "击球前膝盖较直时，下肢很难先向下蓄力再向上蹬伸，身体容易只靠手臂挥拍。",
        "drill": "发球机降低一档球速，固定落点。每球先做分腿垫步，来球落地前主动屈膝下沉，击球时再蹬起。",
        "cue": "先下沉，再挥拍。",
        "severity": "medium",
    },
    "rotation": {
        "title": "转体引拍幅度偏小",
        "why": "肩髋分离和转肩不足时，引拍更像手臂向后拉，身体旋转没有充分参与。",
        "drill": "先做徒手转体：双手持拍放在身前，转肩带动引拍，再让球拍向前挥出；每次随挥后让胸口朝向球网。",
        "cue": "肩先转，手后走。",
        "severity": "high",
    },
    "contact": {
        "title": "击球点离身体偏近",
        "why": "击球点挤在身体旁边时，手臂没有足够空间伸展，动作容易被来球顶住。",
        "drill": "让发球机或陪练把球送到身体前侧一臂距离。在击球区前侧放一个标志物，练习在标志物附近击球，击球后保持手臂与身体之间的空间。",
        "cue": "在身体前侧留出一臂空间。",
        "severity": "high",
    },
    "finish": {
        "title": "随挥收拍偏低或躯干失衡",
        "why": "随挥没有自然收高或击球时躯干倾斜较大，说明击球后的平衡和动作完整性还有提升空间。",
        "drill": "降低球速，每球击出后保持随挥姿势 1 秒再回位；让拍头自然收至肩上方，同时保持头在双脚支撑范围内。",
        "cue": "挥完整，站稳一秒。",
        "severity": "medium",
    },
    "head": {
        "title": "击球前后头部移动较大",
        "why": "击球瞬间抬头或身体晃动会影响对击球点的判断，也会让挥拍方向不稳定。",
        "drill": "用慢速定点球练习：击球瞬间保持视线留在击球区域，击球后再抬头看球的落点。",
        "cue": "先盯住击球区，再抬头看落点。",
        "severity": "low",
    },
    "rhythm": {
        "title": "引拍准备时间偏紧",
        "why": "引拍结束到估计触球的时间较短，可能是准备偏晚，或引拍和向前挥拍衔接得太仓促。",
        "drill": "把发球机频率调慢，来球落地前完成转肩和引拍；先追求从容击球，再逐步提高球速。",
        "cue": "球落地前，拍已准备好。",
        "severity": "low",
    },
}


STROKE_ISSUE_OVERRIDES = {
    "backhand": {
        "stance": {
            "title": "反手击球前屈膝蓄力偏少",
            "why": "反手需要腿部先下沉再蹬转，膝盖较直时容易只靠手臂横向挥拍。",
            "drill": "降低球速，每球先做分腿垫步并屈膝下沉，再蹬转带动双手或单手持拍向前挥出。",
            "cue": "先下沉，再蹬转。",
            "severity": "medium",
        },
        "rotation": {
            "title": "反手转肩引拍不足",
            "why": "反手引拍需要肩线充分转开、球拍离开身体，转肩不足时挥拍空间会被压缩。",
            "drill": "徒手做反手转肩引拍：双肩先转开，球拍离开身体后再向前挥出；每球保持胸口在触球后再转向球网。",
            "cue": "先转肩，把拍带走。",
            "severity": "high",
        },
        "contact": {
            "title": "反手击球点离身体偏近",
            "why": "反手击球点被来球挤在身体旁边时，手臂无法向前伸展，容易被动挡球。",
            "drill": "让发球机或陪练把球送到身体前侧一臂距离，在反手击球区放标志物，练习在标志物前方击球。",
            "cue": "向前迎着球打。",
            "severity": "high",
        },
        "finish": {
            "title": "反手随挥收拍偏低或失衡",
            "why": "反手随挥没有自然收向持拍侧肩上方，或击球时躯干倾斜较大时，动作完整性和平衡会受影响。",
            "drill": "降低球速，每球反手击出后保持随挥姿势 1 秒再回位；让拍头自然收向持拍侧肩上方。",
            "cue": "挥完整，站稳一秒。",
            "severity": "medium",
        },
        "head": {
            "title": "反手击球前后头部移动较大",
            "why": "反手击球时如果提前抬头看落点，头肩晃动会影响对来球和击球点的判断。",
            "drill": "慢速定点反手，触球瞬间保持视线留在击球区，击球后再抬头看落点。",
            "cue": "先盯击球区，再看落点。",
            "severity": "low",
        },
        "rhythm": {
            "title": "反手引拍准备时间偏紧",
            "why": "反手引拍需要更早转肩，引拍到触球时间过短时会来不及把球拍送出去。",
            "drill": "调慢发球机频率，来球落地前完成转肩和引拍，先保持从容挥拍。",
            "cue": "球落地前，转肩准备好。",
            "severity": "low",
        },
    },
    "serve": {
        "stance": {
            "title": "发球蹬地蓄力偏少",
            "why": "发球需要膝关节先下沉再向上蹬伸，膝盖过直时抛球和击球高度容易只靠手臂补足。",
            "drill": "先做分腿垫步和屈膝蹬伸分解，每球抛球前先下沉、蹬起后向上挥拍；降低频率练习。",
            "cue": "先屈膝，再向上蹬。",
            "severity": "medium",
        },
        "rotation": {
            "title": "发球转体与肩髋分离不足",
            "why": "发球蓄力需要肩髋充分转开并在击球前依次转回，转体不足时手臂容易过早发力。",
            "drill": "徒手练习发球引拍：持拍手和抛球手配合转体，先让肩髋转开，再向上挥拍。",
            "cue": "先转体，再向上挥。",
            "severity": "high",
        },
        "contact": {
            "title": "发球击球点偏低或伸展不足",
            "why": "发球触球时持拍手没有充分向上伸展，会压缩击球高度和挥拍空间。",
            "drill": "先做原地抛球击球，把球抛在身体前上方，练习在手臂充分伸展的位置击球；每球保持肘部向上送。",
            "cue": "向上送肘，在高点击球。",
            "severity": "high",
        },
        "finish": {
            "title": "发球随挥与落地平衡不足",
            "why": "发球随挥不自然或击球后躯干失衡时，身体能量传递和落地控制会受影响。",
            "drill": "降低频率，每球发完后保持随挥 1 秒再落地回位，注意重心落在前脚并保持躯干稳定。",
            "cue": "发完整，稳住落地。",
            "severity": "medium",
        },
        "head": {
            "title": "发球抛球与抬头时机不稳定",
            "why": "抛球阶段头部移动过大，或触球前就低头看落点，会影响抛球稳定和击球点判断。",
            "drill": "做抛球定格练习：抛球后保持头部和视线稳定 1 秒，再挥拍击球。",
            "cue": "抛稳再挥，先盯球。",
            "severity": "low",
        },
        "rhythm": {
            "title": "发球节奏衔接偏紧",
            "why": "发球从引拍到击球时间过短，可能是抛球和挥拍衔接仓促。",
            "drill": "先做慢速抛球—引拍—击球分解，保持固定节奏，再逐步加速。",
            "cue": "抛球、引拍、向上挥。",
            "severity": "low",
        },
    },
    "random": {
        "stance": {
            "title": "混合训练中击球前蓄力不足",
            "why": "不同动作交替时更容易只顾赶球而忽略下肢下沉，先确认每球类型再保持统一准备姿势。",
            "drill": "先分动作慢速定点练习，每球先分腿垫步并屈膝下沉，再完成对应挥拍。",
            "cue": "先准备，再挥拍。",
            "severity": "medium",
        },
        "rotation": {
            "title": "混合训练中转体引拍不足",
            "why": "动作类型切换时如果没有先转肩引拍，容易用手臂临时找球。",
            "drill": "先把正手、反手、发球分开做徒手转体引拍，再混合练习，每球先转肩再挥出。",
            "cue": "先转体，再出手。",
            "severity": "high",
        },
        "contact": {
            "title": "混合训练中击球空间不足",
            "why": "动作切换时脚步调整稍慢，击球点容易贴近身体。",
            "drill": "用慢速多球或发球机交替送球，先在身体前侧留出挥拍空间，再完成击球。",
            "cue": "给手臂留出空间。",
            "severity": "high",
        },
        "finish": {
            "title": "混合训练中随挥与平衡不足",
            "why": "不同动作交替时容易击完就赶下一球，随挥和回位不完整。",
            "drill": "每球击出后保持随挥 1 秒并回到准备位置，再处理下一球。",
            "cue": "挥完整，稳一下。",
            "severity": "medium",
        },
        "head": {
            "title": "混合训练中头部移动较大",
            "why": "动作切换时视线和头部晃动会让击球点判断更不稳定。",
            "drill": "慢速交替练习正反手，触球瞬间保持视线留在击球区，击球后再抬头。",
            "cue": "先看球，再看落点。",
            "severity": "low",
        },
        "rhythm": {
            "title": "混合训练中引拍准备偏紧",
            "why": "动作交替时引拍和向前挥拍衔接仓促，准备时间不足。",
            "drill": "先把混合球速降下来，来球落地前完成对应动作的引拍，再逐步加速。",
            "cue": "球落地前，拍已准备好。",
            "severity": "low",
        },
    },
}

STROKE_DIMENSION_LABELS = {
    "backhand": {"rotation": "转肩引拍"},
    "serve": {
        "stance": "蹬地蓄力",
        "rotation": "转体与肩髋分离",
        "contact": "向上击球伸展",
        "finish": "随挥与落地平衡",
        "head": "头部与抛球稳定",
        "rhythm": "发球节奏",
    },
}

POWER_CHAIN_COACHING = {
    "backhand": {
        "title": "反手转髋转肩启动偏晚，可能由手臂抢发力",
        "why": "反手动作里肩、肘或持拍手峰值早于髋部时，挥拍可能主要靠上肢横向加速，下肢和躯干没有先把力量送出来。",
        "drill": "先做反手分解：分腿垫步 → 屈膝蹬起 → 转髋带肩 → 肩带肘手挥出；再降低球速练习。",
        "cue": "先转髋肩，再送拍。",
    },
    "serve": {
        "title": "发球上肢峰值偏早，蹬地转体启动不足",
        "why": "发球时肩、肘或持拍手速度峰值早于髋部旋转，常见于下肢没有先蹬起、转体没有先启动，只能靠手臂向上补速度。",
        "drill": "先做发球分解：屈膝蹬地 → 转髋转肩 → 肘部向上 → 持拍手加速；每次抛球前先完成下沉蓄力。",
        "cue": "先蹬起转体，再向上挥。",
    },
    "random": {
        "title": "混合训练中出现上肢先于髋肩发力的迹象",
        "why": "动作切换时容易赶时间，髋肩启动不充分时手臂会先加速。",
        "drill": "先按正手、反手、发球分别做分解练习，再混合练习，每球都让髋肩先启动。",
        "cue": "先髋肩，后手臂。",
    },
}


def _finite(value):
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _values(metrics, key):
    return [float(m[key]) for m in metrics if _finite(m.get(key))]


def _avg(values):
    return round(sum(values) / len(values), 1) if values else None


def _fmt(value, digits=1):
    return "—" if value is None else f"{value:.{digits}f}"


def _clamp(value, lo, hi):
    return max(lo, min(hi, float(value)))


def _lerp_score(value, bad, threshold, ideal, min_score=44.0, thresh_score=74.0, max_score=95.0):
    """Piecewise-linear continuous sub-score mapping bad -> threshold -> ideal."""
    if value is None:
        return None
    v = float(value)
    if ideal >= threshold:
        if v >= threshold:
            span = max(ideal - threshold, 1e-6)
            return round(_clamp(thresh_score + (v - threshold) / span * (max_score - thresh_score), thresh_score, max_score), 1)
        span = max(threshold - bad, 1e-6)
        return round(_clamp(thresh_score - (threshold - v) / span * (thresh_score - min_score), min_score, thresh_score), 1)
    if v <= threshold:
        span = max(threshold - ideal, 1e-6)
        return round(_clamp(thresh_score + (threshold - v) / span * (max_score - thresh_score), thresh_score, max_score), 1)
    span = max(bad - threshold, 1e-6)
    return round(_clamp(thresh_score - (v - threshold) / span * (thresh_score - min_score), min_score, thresh_score), 1)


def _dimension(key, status, value, unit, evidence, target, note="", confidence="medium", stroke="forehand", subscore=None):
    label, meaning = DIMENSION_META[key]
    label = STROKE_DIMENSION_LABELS.get(_stroke_family(stroke), {}).get(key, label)
    item = {
        "key": key,
        "label": label,
        "meaning": meaning,
        "status": status,
        "value": value,
        "unit": unit,
        "evidence": evidence,
        "target": target,
        "note": note,
        "confidence": confidence,
    }
    if subscore is not None:
        item["subscore"] = round(float(subscore), 1)
    return item


def _stroke_label(stroke):
    return STROKE_LABELS.get(stroke, stroke or "待确认")


def _stroke_family(stroke):
    """Map detailed auto guesses onto the four coaching rule families."""
    value = str(stroke or "")
    if value.startswith("backhand"):
        return "backhand"
    if value.startswith("serve"):
        return "serve"
    if value == "forehand":
        return "forehand"
    if value == "random":
        return "random"
    return "unknown"


def _scene(value):
    return value if value in SCENES else "unspecified"


def _pick_stroke(analysis, meta, valid, swings):
    hint = (meta or {}).get("stroke_hint") or "auto"
    if hint in {"forehand", "backhand", "serve", "random"}:
        return hint, "user"
    trusted = []
    for swing in valid:
        guess = swing.get("guess")
        if guess in (None, "unknown", "soft_touch"):
            continue
        if swing.get("guess_confidence") == "low":
            continue
        family = _stroke_family(guess)
        if family in {"forehand", "backhand", "serve"}:
            trusted.append(family)
    if not trusted:
        return "unknown", "auto"
    counts = Counter(trusted)
    guess, count = counts.most_common(1)[0]
    if count >= 2 or len(trusted) == 1:
        return guess, "auto"
    return "unknown", "auto"


def _swing_label(swing, hint):
    if hint in {"forehand", "backhand", "serve"}:
        return STROKE_LABELS[hint]
    guess = swing.get("guess")
    if guess in (None, "unknown") or swing.get("guess_confidence") == "low":
        return STROKE_LABELS["unknown"]
    return _stroke_label(guess)


def _issue_template(stroke, key):
    template = dict(ISSUE_LIBRARY[key])
    family = _stroke_family(stroke)
    override_stroke = "random" if family in {"random", "unknown"} else family
    template.update(STROKE_ISSUE_OVERRIDES.get(override_stroke, {}).get(key, {}))
    return template


def _power_chain_template(stroke):
    family = _stroke_family(stroke)
    if family == "forehand":
        return {
            "title": "上肢峰值偏早，可能抢在髋肩之前发力",
            "why": "肩、肘或持拍手速度峰值早于髋部旋转峰值时，挥拍可能更多依靠上肢主动加速，下肢蹬伸和转体的力量没有充分先传到躯干。",
            "drill": "先做徒手分解：分腿垫步 → 屈膝蹬起 → 转髋带肩 → 肩带肘手挥出；再降低发球机球速，每球刻意让髋肩先启动、手臂最后加速。",
            "cue": "髋肩先起，手臂后到。",
        }
    return dict(POWER_CHAIN_COACHING.get(family, POWER_CHAIN_COACHING["random"]))


def _summarize_power_chain(valid):
    cards = []
    for swing in valid:
        chain = swing.get("power_chain")
        if isinstance(chain, dict) and chain.get("available"):
            cards.append(chain)
    if not cards:
        if not valid:
            reason = "没有足够的有效姿态样本，未计算动力链时序。"
        elif any(isinstance(s.get("power_chain"), dict) for s in valid):
            reasons = [
                str((s.get("power_chain") or {}).get("reason") or "").strip()
                for s in valid if isinstance(s.get("power_chain"), dict)
            ]
            reason = next((item for item in reasons if item), "有效样本中的时序峰值不足，未计算动力链时序。")
        else:
            reason = "这组记录由旧版本生成，没有动力链时序数据；重新分析后可生成。"
        return {
            "available": False,
            "reason": reason,
            "available_swings": 0,
            "total_valid": len(valid),
            "segments": [],
            "order": [],
            "order_label": "",
            "matched": 0,
            "pair_total": 4,
            "window_s": list(POWER_CHAIN_WINDOW_S),
            "sequence_score": None,
            "pattern": "unavailable",
            "status": "unknown",
            "headline": "暂无动力链时序",
            "evidence": "",
            "cue": "先保证人物全身清晰入镜，并重新分析记录。",
            "note": POWER_CHAIN_DISCLAIMER,
            "confidence": "low",
        }

    bucket = {}
    for key, label, short, unit in POWER_CHAIN_SEGMENTS:
        bucket[key] = {"label": label, "short": short, "unit": unit, "peaks": [], "times": []}
    patterns = Counter()
    matched_values = []
    scores = []
    arm_early_count = 0
    for chain in cards:
        patterns[chain.get("pattern") or "mixed"] += 1
        if chain.get("arm_early"):
            arm_early_count += 1
        if _finite(chain.get("matched")):
            matched_values.append(float(chain["matched"]))
        if _finite(chain.get("sequence_score")):
            scores.append(float(chain["sequence_score"]))
        for segment in chain.get("segments") or []:
            key = segment.get("key")
            if key not in bucket or not _finite(segment.get("peak_time_s")):
                continue
            bucket[key]["peaks"].append(float(segment.get("peak") or 0.0))
            bucket[key]["times"].append(float(segment["peak_time_s"]))

    segments = []
    for key, label, short, unit in POWER_CHAIN_SEGMENTS:
        item = bucket[key]
        if not item["times"]:
            continue
        peak_time = float(median(item["times"]))
        segments.append({
            "key": key,
            "label": label,
            "short": short,
            "unit": unit,
            "peak": round(float(median(item["peaks"])), 2),
            "peak_time_s": round(peak_time, 3),
            "relative_ms": int(round(peak_time * 1000.0)),
        })
    segments.sort(key=lambda item: item["peak_time_s"])
    order = [item["key"] for item in segments]
    order_label = " → ".join(item["short"] for item in segments)
    count = len(cards)
    sequential_count = patterns.get("sequential", 0) + patterns.get("mostly_sequential", 0)
    if arm_early_count >= max(1, math.ceil(count * 0.40)):
        pattern = "arm_early"
        status = "watch"
        headline = "多数有效挥拍中，肩、肘或手部峰值早于髋部，可能更依赖上肢主动发力。"
        cue = "先让屈膝蹬伸、转髋和转肩启动，手臂最后跟随加速。"
    elif sequential_count >= max(1, math.ceil(count * 0.60)):
        pattern = "mostly_sequential" if patterns.get("sequential", 0) < max(1, math.ceil(count * 0.60)) else "sequential"
        status = "good"
        headline = "多数有效挥拍呈下肢 → 髋 → 肩 → 肘 → 手的发力顺序。"
        cue = "保持下肢先启动、髋肩带动、手臂最后加速的顺序。"
    else:
        pattern = "mixed"
        status = "info"
        headline = "各环节峰值较交错，当前样本尚未形成稳定的自下而上顺序。"
        cue = "先放慢挥速，练习蹬地、转髋、转肩、挥臂的连续衔接。"

    matched = round(float(median(matched_values)), 1) if matched_values else 0
    sequence_score = int(round(float(median(scores)))) if scores else None
    evidence = (
        f"基于 {count} 个有效挥拍的中位峰值时刻：" + order_label
        + "（" + "，".join(
            f"{item['short']} {item['relative_ms']:+d} ms" for item in segments
        ) + "）。"
    )
    confidence = "high" if count >= 5 else ("medium" if count >= 2 else "low")
    return {
        "available": True,
        "reason": "",
        "available_swings": count,
        "total_valid": len(valid),
        "segments": segments,
        "order": order,
        "order_label": order_label,
        "matched": matched,
        "pair_total": 4,
        "window_s": list(POWER_CHAIN_WINDOW_S),
        "sequence_score": sequence_score,
        "pattern": pattern,
        "status": status,
        "arm_early_swings": arm_early_count,
        "headline": headline,
        "evidence": evidence,
        "cue": cue,
        "note": POWER_CHAIN_DISCLAIMER,
        "confidence": confidence,
    }


def build_coaching(analysis, meta=None):
    """Return a JSON-serialisable coaching report for one analysis session."""
    meta = meta or {}
    swings = analysis.get("swings") or []
    valid = [s for s in swings if s.get("metrics") and float(s.get("pose_quality") or 0) >= 0.65]
    metrics = [s["metrics"] for s in valid]
    detection = float(analysis.get("pose_detection_rate") or 0)
    stroke, stroke_source = _pick_stroke(analysis, meta, valid, swings)
    stroke_label = _stroke_label(stroke)
    stroke_family = _stroke_family(stroke)
    detailed_count = len(swings)
    total = int(analysis.get("swings_detected") or detailed_count)
    valid_count = len(valid)
    coverage = round(valid_count / detailed_count, 2) if detailed_count else 0.0

    knee = _avg(_values(metrics, "knee_min_hitting_side"))
    knee_other = _avg(_values(metrics, "knee_min_other_side"))
    separation = _avg(_values(metrics, "hip_shoulder_separation_max"))
    shoulder = _avg(_values(metrics, "shoulder_rotation_range"))
    reach = _avg(_values(metrics, "contact_side_reach"))
    body_distance = _avg(_values(metrics, "contact_body_distance"))
    contact_height_vals = _values(metrics, "contact_height")
    contact_height = _avg(contact_height_vals)
    contact_height_sd = (
        round(math.sqrt(sum((v - contact_height) ** 2 for v in contact_height_vals) / len(contact_height_vals)), 2)
        if len(contact_height_vals) >= 2 and contact_height is not None else None
    )
    trophy_height = _avg(_values(metrics, "trophy_prep_height"))
    finish = _avg(_values(metrics, "finish_height"))
    lean = _avg(_values(metrics, "trunk_lean_deg"))
    head = _avg(_values(metrics, "head_movement"))
    rhythm = _avg(_values(metrics, "backswing_to_contact_s"))
    power_chain = _summarize_power_chain(valid)

    dimensions = []
    if valid_count:
        stance_watch = knee is not None and (knee > 150 or knee < 95)
        if knee is None:
            stance_sub = None
        elif knee >= 122:
            stance_sub = _lerp_score(knee, bad=174.0, threshold=150.0, ideal=122.0)
        else:
            stance_sub = _lerp_score(knee, bad=75.0, threshold=95.0, ideal=122.0)
        dimensions.append(_dimension(
            "stance", "watch" if stance_watch else "good", knee, "°",
            f"击球前持拍侧最小膝角约 {_fmt(knee, 0)}°（另一侧约 {_fmt(knee_other, 0)}°）",
            "先主动屈膝下沉，再蹬伸击球" if stance_watch else "保持当前的屈膝蓄力",
            "角度越大表示膝关节越直；单机位估算仅适合同机位趋势对比。",
            stroke=stroke, subscore=stance_sub,
        ))

        rotation_watch = ((separation is not None and separation < 15)
                          or (shoulder is not None and shoulder < 30))
        sep_sub = _lerp_score(separation, bad=4.0, threshold=15.0, ideal=32.0)
        sh_sub = _lerp_score(shoulder, bad=10.0, threshold=30.0, ideal=72.0)
        rot_parts = [v for v in (sep_sub, sh_sub) if v is not None]
        rot_sub = round(min(rot_parts) * 0.6 + (sum(rot_parts) / len(rot_parts)) * 0.4, 1) if rot_parts else None
        dimensions.append(_dimension(
            "rotation", "watch" if rotation_watch else "good", separation, "°",
            f"髋肩最大分离约 {_fmt(separation, 0)}°，肩线转动范围约 {_fmt(shoulder, 0)}°",
            "引拍时让肩转得比髋更多，击球时再顺次转回" if rotation_watch else "保持转肩带动引拍",
            "单机位对旋转角度较敏感，需结合视频确认。",
            stroke=stroke, subscore=rot_sub,
        ))

        if stroke_family == "serve":
            contact_watch = contact_height is not None and contact_height < 1.25
            contact_value = contact_height
            contact_unit = "相对肩高"
            contact_sub = _lerp_score(contact_height, bad=0.80, threshold=1.25, ideal=1.65)
            extra_serve = ""
            if trophy_height is not None:
                extra_serve += f"，奖杯姿势抛球手高约 {_fmt(trophy_height, 2)}"
            if contact_height_sd is not None:
                extra_serve += f"，击球高度波动 ±{contact_height_sd:.2f}"
            contact_evidence = (
                f"发球击球时持拍手相对肩高约 {_fmt(contact_height, 2)}（肩=1），"
                f"持拍手侧向伸展约 {_fmt(reach, 2)}{extra_serve}"
            )
            contact_target = (
                "把球抛在身体前上方，在手臂充分伸展的高点击球"
                if contact_watch else "保持向上伸展的高点击球与稳定抛球高度"
            )
            contact_note = "发球高度按肩高归一化，同时参考奖杯姿势抛球手准备高度与高点一致性；单机位估算需结合画面确认。"
        elif stroke_family == "backhand":
            if body_distance is not None:
                contact_value = body_distance
                contact_threshold = 0.55
                contact_watch = body_distance < contact_threshold
                contact_sub = _lerp_score(body_distance, bad=0.20, threshold=contact_threshold, ideal=1.10)
                contact_evidence = (
                    f"反手击球时持拍手离躯干中线水平距离约 {_fmt(body_distance, 2)} 倍肩宽，"
                    f"击球高度约 {_fmt(contact_height, 2)}（髋=0、肩=1）"
                )
            else:
                abs_reach = round(abs(reach), 2) if reach is not None else None
                contact_value = abs_reach
                contact_threshold = 0.50
                contact_watch = abs_reach is not None and abs_reach < contact_threshold
                contact_sub = _lerp_score(abs_reach, bad=0.15, threshold=contact_threshold, ideal=0.95)
                contact_evidence = (
                    f"反手击球时持拍手相对身体侧向伸展幅度约 {_fmt(abs_reach, 2)}，"
                    f"击球高度约 {_fmt(contact_height, 2)}（髋=0、肩=1）"
                )
            contact_unit = "身体比例"
            contact_target = (
                "把反手击球点放到身体前侧，给手臂留出一臂空间"
                if contact_watch else "保持击球点与身体之间的空间"
            )
            contact_note = "反手按离身距离/绝对伸展幅度评估，避免跨身击球方向导致误报；低球不等同于错误。"
        else:
            reach_threshold = 0.55
            contact_watch = reach is not None and reach < reach_threshold
            contact_value = reach
            contact_unit = "身体比例"
            contact_sub = _lerp_score(reach, bad=0.20, threshold=reach_threshold, ideal=0.95)
            extra_dist = f"，离身水平距约 {_fmt(body_distance, 2)}" if body_distance is not None else ""
            contact_evidence = (
                f"击球时持拍手相对身体侧向伸展约 {_fmt(reach, 2)}{extra_dist}，"
                f"击球高度约 {_fmt(contact_height, 2)}（髋=0、肩=1）"
            )
            contact_target = (
                "把击球点放到身体前侧，给手臂留出一臂空间"
                if contact_watch else "保持击球点与身体之间的空间"
            )
            contact_note = "伸展值越大表示击球点离身体越远；低球不等同于错误。"
        dimensions.append(_dimension(
            "contact", "watch" if contact_watch else "good", contact_value, contact_unit,
            contact_evidence, contact_target, contact_note, stroke=stroke, subscore=contact_sub,
        ))

        lean_limit = 32.0 if stroke_family == "serve" else 18.0
        finish_watch = ((finish is not None and finish < 0) or (lean is not None and lean > lean_limit))
        fin_sub = _lerp_score(finish, bad=-0.35, threshold=0.0, ideal=0.45)
        lean_sub = _lerp_score(lean, bad=lean_limit + 16.0, threshold=lean_limit, ideal=max(4.0, lean_limit - 12.0))
        fin_parts = [v for v in (fin_sub, lean_sub) if v is not None]
        finish_sub = round(min(fin_parts) * 0.6 + (sum(fin_parts) / len(fin_parts)) * 0.4, 1) if fin_parts else None
        dimensions.append(_dimension(
            "finish", "watch" if finish_watch else "good", finish, "相对肩高",
            f"随挥拍头最高点相对肩高约 {_fmt(finish, 2)}，击球时躯干倾角约 {_fmt(lean, 0)}°",
            "随挥后让拍头自然收高，保持身体平衡" if finish_watch else "保持完整随挥和平衡",
            "发球允许更大的自然侧倾（阈值 32°）；随挥高度为相对估算，不用于判断球速。"
            if stroke_family == "serve" else "随挥高度为相对估算，不用于判断击球质量或球速。",
            stroke=stroke, subscore=finish_sub,
        ))

        head_watch = head is not None and head > 0.25
        head_sub = _lerp_score(head, bad=0.50, threshold=0.25, ideal=0.06)
        dimensions.append(_dimension(
            "head", "watch" if head_watch else "good", head, "躯干长度",
            f"击球前后头部移动约 {_fmt(head, 2)} 个躯干长度",
            "击球瞬间保持头部稳定，击球后再抬头看落点" if head_watch else "保持击球时的头部稳定",
            stroke=stroke, subscore=head_sub,
        ))

        rhythm_watch = rhythm is not None and rhythm < 0.16
        rhythm_sub = _lerp_score(rhythm, bad=0.05, threshold=0.16, ideal=0.30, min_score=56.0, thresh_score=76.0, max_score=92.0)
        dimensions.append(_dimension(
            "rhythm", "info" if rhythm_watch else "good", rhythm, "秒",
            f"引拍结束到估计触球约 {_fmt(rhythm, 2)} 秒",
            "来球落地前完成转肩准备，给引拍留出时间" if rhythm_watch else "保持当前引拍节奏",
            "腕速与声音只用于估计触球时刻，这一项可信度较低（在总分中权重减半）。",
            confidence="low",
            stroke=stroke, subscore=rhythm_sub,
        ))
    else:
        for key in DIMENSION_META:
            dimensions.append(_dimension(
                key, "unknown", None, "", "没有足够的有效姿态样本", "先保证人物全身清晰入镜，再重新录制",
                "缺少可计算的指标，未做推断。", confidence="low",
                stroke=stroke,
            ))

    def ids_for(key, predicate):
        return [s["id"] for s in valid if predicate(s.get("metrics") or {})]

    def _backhand_contact_watch(m):
        if _finite(m.get("contact_body_distance")):
            return float(m["contact_body_distance"]) < 0.55
        return _finite(m.get("contact_side_reach")) and abs(float(m["contact_side_reach"])) < 0.50

    lean_limit = 32.0 if stroke_family == "serve" else 18.0
    related = {
        "stance": ids_for("stance", lambda m: _finite(m.get("knee_min_hitting_side")) and (float(m["knee_min_hitting_side"]) > 150 or float(m["knee_min_hitting_side"]) < 95)),
        "rotation": ids_for("rotation", lambda m: ((_finite(m.get("hip_shoulder_separation_max")) and float(m["hip_shoulder_separation_max"]) < 15) or (_finite(m.get("shoulder_rotation_range")) and float(m["shoulder_rotation_range"]) < 30))),
        "contact": ids_for(
            "contact",
            (lambda m: _finite(m.get("contact_height")) and float(m["contact_height"]) < 1.25)
            if stroke_family == "serve"
            else (_backhand_contact_watch if stroke_family == "backhand"
                  else (lambda m: _finite(m.get("contact_side_reach")) and float(m["contact_side_reach"]) < 0.55)),
        ),
        "finish": ids_for("finish", lambda m: ((_finite(m.get("finish_height")) and float(m["finish_height"]) < 0) or (_finite(m.get("trunk_lean_deg")) and float(m["trunk_lean_deg"]) > lean_limit))),
        "head": ids_for("head", lambda m: _finite(m.get("head_movement")) and float(m["head_movement"]) > 0.25),
        "rhythm": ids_for("rhythm", lambda m: _finite(m.get("backswing_to_contact_s")) and float(m["backswing_to_contact_s"]) < 0.16),
    }
    if valid:
        related["power_chain"] = [
            s["id"] for s in valid
            if isinstance(s.get("power_chain"), dict)
            and s["power_chain"].get("available")
            and s["power_chain"].get("status") == "watch"
        ]

    severity_rank = {"high": 0, "medium": 1, "low": 2}
    issues = []
    if valid_count:
        for dim in dimensions:
            if dim["status"] != "watch" and not (dim["key"] == "rhythm" and dim["status"] == "info"):
                continue
            template = _issue_template(stroke, dim["key"])
            issues.append({
                "id": dim["key"],
                "title": template["title"],
                "severity": template["severity"],
                "evidence": dim["evidence"],
                "why": template["why"],
                "drill": template["drill"],
                "cue": template["cue"],
                "target": dim["target"],
                "swings": related[dim["key"]][:5],
                "confidence": dim["confidence"],
            })
        if power_chain.get("status") == "watch":
            pc_template = _power_chain_template(stroke)
            issues.append({
                "id": "power_chain",
                "title": pc_template["title"],
                "severity": "medium",
                "evidence": power_chain["evidence"],
                "why": pc_template["why"],
                "drill": pc_template["drill"],
                "cue": pc_template["cue"],
                "target": "下次复测看膝、髋、肩、肘、手的峰值时刻是否依次向触球靠近。",
                "swings": related.get("power_chain", [])[:5],
                "confidence": power_chain["confidence"],
            })
    else:
        issues.append({
            "id": "no_pose",
            "title": "没有获得可靠的动作数据",
            "severity": "high",
            "evidence": f"识别到 {total} 个候选挥拍，但完成精细分析的样本为 {valid_count} 个，扫描姿态检出率约 {detection:.0%}。",
            "why": "人物太远、画面太暗、身体被遮挡、多人同时入镜或机位不稳定时，姿态模型可能找不到关键点。",
            "drill": "把手机固定在稳定位置，使用 1080P 60fps；确保全身、双脚和挥拍空间都在画面内。若人物较远或旁边有人，在导入页框选你的活动范围，先拍 8–10 个定点正手。",
            "cue": "先让模型看清你，再谈动作评分。",
            "target": "下次复测目标：至少获得 8 个可分析挥拍，且姿态检出率达到 70%。",
            "swings": [],
            "confidence": "low",
        })

    issues.sort(key=lambda item: severity_rank.get(item["severity"], 9))

    strengths = []
    for dim in dimensions:
        if dim["status"] == "good":
            strengths.append({"title": dim["label"], "evidence": dim["evidence"]})
    if not strengths and valid_count:
        strengths.append({"title": "已获得可用的动作数据", "evidence": f"本次有 {valid_count} 个挥拍完成精细分析，可继续积累同机位样本。"})

    if valid_count:
        weighted_sum = 0.0
        weight_total = 0.0
        for dim in dimensions:
            sub = dim.get("subscore")
            if sub is None:
                if dim["status"] == "good":
                    sub = 84.0
                elif dim["status"] == "watch":
                    sub = 58.0
                else:
                    continue
            weight = 0.5 if dim["key"] == "rhythm" else 1.0
            weighted_sum += float(sub) * weight
            weight_total += weight
        score = round(weighted_sum / weight_total) if weight_total > 0 else None
    else:
        score = None

    if valid_count >= 6 and detection >= 0.75:
        confidence = "high"
        confidence_label = "较高"
    elif valid_count >= 2 and detection >= 0.5:
        confidence = "medium"
        confidence_label = "中等"
    else:
        confidence = "low"
        confidence_label = "较低"

    if valid_count:
        good_labels = [d["label"] for d in dimensions if d["status"] == "good"][:2]
        issue_titles = [i["title"] for i in issues[:2]]
        summary = (
            f"本次按「{stroke_label}」规则分析：识别 {total} 个候选挥拍，"
            f"{detailed_count} 个完成精细分析，其中 {valid_count} 个有效样本，"
            f"扫描姿态检出率 {detection:.0%}。"
        )
        if good_labels:
            summary += "表现较稳：" + "、".join(good_labels) + "。"
        if issue_titles:
            summary += "优先调整：" + "、".join(issue_titles) + "。"
        else:
            summary += "未触发明显风险规则，建议保持动作并继续积累同机位样本。"
        if power_chain.get("available") and power_chain.get("status") == "watch":
            summary += "动力链时序提示：" + power_chain["headline"]
        if stroke == "unknown":
            summary += "自动分类置信度不足，建议手动选择正手、反手、发球或随机混合后保存重算。"
        elif stroke == "random":
            summary += "随机混合不会强行把整场归为某一动作，逐球分类请结合画面复核。"
    else:
        summary = (
            f"本次按「{stroke_label}」规则分析：识别 {total} 个候选挥拍，"
            f"{detailed_count} 个完成精细分析，但没有获得可靠的动作测量"
            f"（扫描姿态检出率 {detection:.0%}）。请先调整拍摄距离、光线或框选范围，再重新分析。"
        )

    training_plan = []
    for issue in issues[:2]:
        training_plan.append({
            "title": issue["title"],
            "detail": issue["drill"],
            "dose": "建议 2–3 组 × 10 球，先慢速定点，再逐步加速。",
        })
    if valid_count:
        training_plan.append({
            "title": "同机位复测",
            "detail": (
                "下次保持相同机位、相同击球类型，录制 8–10 球。"
                + ("混合训练建议先固定动作顺序，便于逐球复核。" if stroke_family == "random" else "")
                + "先看动作是否更稳定，再比较本次重点指标的变化。"
            ),
            "dose": "训练结束前复测一组，作为下一次基线。",
        })
    else:
        training_plan.append({
            "title": "先拍一段可用素材",
            "detail": "使用 1080P 60fps，人物全身入镜；单人侧后方 45° 或持拍侧正侧面优先。远景、多人场景在导入页框选活动范围。",
            "dose": f"定点{stroke_label} 8–10 球，先验证识别效果。",
        })

    video_name = (meta.get("video_name") or (analysis.get("video") or {}).get("file") or "训练视频")
    created_at = meta.get("created_at") or datetime.now().isoformat(timespec="seconds")
    duration = (analysis.get("video") or {}).get("duration_s")
    hand = analysis.get("racket_hand") or meta.get("hand") or "auto"
    hand_label = {"left": "左手", "right": "右手"}.get(hand, "自动判断")
    scene = _scene((meta or {}).get("scene"))
    scene_label = SCENE_LABELS[scene]
    train_day = meta.get("training_date") or str(created_at)[:10]
    date_line = (
        f"训练日期：{train_day}（分析于 {created_at[:10]}）"
        if train_day != created_at[:10] else f"训练日期：{train_day}"
    )
    brief_lines = [
        "网球训练自动复盘摘要",
        f"文件：{video_name}",
        date_line,
        f"训练场景：{scene_label}",
        f"击球类型：{stroke_label}（{'用户指定' if stroke_source == 'user' else '自动识别'}，需结合画面复核）",
        f"持拍手：{hand_label}",
        f"视频时长：{duration or '未知'} 秒；识别候选挥拍 {total} 个，完成精细分析 {detailed_count} 个，其中有效样本 {valid_count} 个，姿态检出率 {detection:.0%}",
        f"规则初筛分：{score if score is not None else '未评分'} / 100（仅作同一机位趋势参考）",
        "",
        "动作观察：",
    ]
    for dim in dimensions:
        brief_lines.append(f"- {dim['label']}：{dim['status']}；{dim['evidence']}")
    brief_lines.append("")
    brief_lines.append("动力链时序（单机位代理指标，不代表肌肉用力或真实效率）：")
    if power_chain.get("available"):
        brief_lines.append(f"- 顺序：{power_chain['order_label']}；环节顺接 {power_chain['matched']}/4；可用样本 {power_chain['available_swings']}/{power_chain['total_valid']}。")
        brief_lines.append(f"- {power_chain['headline']}")
        brief_lines.append(f"- {power_chain['evidence']}")
        brief_lines.append(f"- 提示：{power_chain['cue']}")
    else:
        brief_lines.append(f"- 暂无：{power_chain['reason']}")
    brief_lines.append(f"- 局限：{POWER_CHAIN_DISCLAIMER}")
    if issues:
        brief_lines.append("")
        brief_lines.append("优先建议：")
        for i, issue in enumerate(issues[:3], 1):
            brief_lines.append(f"{i}. {issue['title']}：{issue['why']} 练习：{issue['drill']} 提示：{issue['cue']}")
    brief_lines.extend([
        "",
        "请结合原视频关键帧复核动作；单目估算不等同于专业教练诊断。",
    ])

    swing_rows = []
    for swing in swings:
        m = swing.get("metrics") or {}
        swing_rows.append({
            "id": swing.get("id"),
            "time_s": swing.get("time_s"),
            "label": _swing_label(swing, meta.get("stroke_hint") or "auto"),
            "guess": swing.get("guess"),
            "stroke_source": "user" if (meta.get("stroke_hint") or "auto") in {"forehand", "backhand", "serve"} else "auto",
            "stroke_confidence": (
                "user" if (meta.get("stroke_hint") or "auto") in {"forehand", "backhand", "serve"}
                else (swing.get("guess_confidence") or "unknown")
            ),
            "pose_quality": swing.get("pose_quality"),
            "contact_frame": swing.get("contact_frame"),
            "elbow_angle_contact": m.get("elbow_angle_contact"),
            "knee_min_hitting_side": m.get("knee_min_hitting_side"),
            "hip_shoulder_separation_max": m.get("hip_shoulder_separation_max"),
            "shoulder_rotation_range": m.get("shoulder_rotation_range"),
            "contact_side_reach": m.get("contact_side_reach"),
            "contact_body_distance": m.get("contact_body_distance"),
            "contact_height": m.get("contact_height"),
            "trophy_prep_height": m.get("trophy_prep_height"),
            "finish_height": m.get("finish_height"),
            "trunk_lean_deg": m.get("trunk_lean_deg"),
            "head_movement": m.get("head_movement"),
            "backswing_to_contact_s": m.get("backswing_to_contact_s"),
            "power_chain_status": (swing.get("power_chain") or {}).get("status") if isinstance(swing.get("power_chain"), dict) else None,
            "power_chain_order": (swing.get("power_chain") or {}).get("order_label") if isinstance(swing.get("power_chain"), dict) else None,
        })

    return {
        "version": VERSION,
        "video_name": video_name,
        "created_at": created_at,
        "stroke": stroke,
        "stroke_label": stroke_label,
        "stroke_source": stroke_source,
        "scene": scene,
        "scene_label": scene_label,
        "racket_hand": hand,
        "racket_hand_label": hand_label,
        "total_swings": total,
        "detailed_swings": detailed_count,
        "valid_swings": valid_count,
        "coverage": coverage,
        "pose_detection_rate": round(detection, 3),
        "score": score,
        "score_label": "规则初筛分",
        "confidence": confidence,
        "confidence_label": confidence_label,
        "summary": summary,
        "dimensions": dimensions,
        "issues": issues,
        "strengths": strengths,
        "training_plan": training_plan,
        "swings": swing_rows,
        "power_chain": power_chain,
        "ai_brief": "\n".join(brief_lines),
        "disclaimer": "本报告由本地姿态模型与固定规则自动生成，关节角度为单目估算，不等同于专业教练诊断。请结合原视频画面复核，尤其注意遮挡、机位变化和低置信度片段。",
    }
