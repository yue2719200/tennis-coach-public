"""Short, user-seeded yellow-ball tracks and ground-plane measurements."""
import math
import cv2
import numpy as np

HSV_LOW = (18, 48, 95)
HSV_HIGH = (54, 255, 255)


def point(pair):
    x, y = map(float, pair)
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise ValueError("请在画面内标记。")
    return [x, y]


def validate_corners(raw_corners):
    if not isinstance(raw_corners, list) or len(raw_corners) != 4:
        raise ValueError("请按顺序标记四个单打场角，确保场地完整可见。")
    corners = np.float32([point(p) for p in raw_corners])
    if len(corners) != 4 or not cv2.isContourConvex(corners) or cv2.contourArea(corners) < .015:
        raise ValueError("请按顺序标记四个单打场角，确保场地完整可见。")
    return corners


def measure(body):
    corners = validate_corners(body.get("corners"))
    court = np.float32([[0, 0], [8.23, 0], [8.23, 23.77], [0, 23.77]])
    transform = cv2.getPerspectiveTransform(corners, court)
    start, bounce = point(body["start"]), point(body["bounce"])
    times = [float(body[k]) for k in ("t0", "t1")]
    duration = times[1] - times[0]
    if not (0 <= times[0] and .08 <= duration <= 5):
        raise ValueError("请检查出球与第一次落地时刻，间隔应在 0.08 至 5 秒内。")
    for p in [start, bounce]:
        if abs(transform[2] @ [*p, 1]) < .0001:
            raise ValueError("标记超出可测范围。")
    origin, landing = cv2.perspectiveTransform(np.float32([[start, bounce]]), transform)[0]
    if not all(-6 <= x <= 14.23 and -9 <= y <= 32.77 for x, y in [origin, landing]):
        raise ValueError("投影位置异常，请检查机位和场角顺序。")
    speed = float(np.linalg.norm(origin - landing)) * 3.6 / duration
    if not 1 <= speed <= 300:
        raise ValueError("速度超出合理范围，请复核时间和机位。")
    kind = body["kind"]
    target = int(body["target"])
    if kind not in ("feed", "return") or target not in range(6):
        raise ValueError("请选择来球或回球和目标区。")
    camera_side = body.get("camera_side") if body.get("camera_side") in ("near", "far") else "near"
    x, y = map(float, landing)
    if (kind == "feed" and camera_side == "near") or (kind == "return" and camera_side == "far"):
        y = 23.77 - y
        x = 8.23 - x
    x, y = round(x, 4), round(y, 4)
    zone = None
    if 0 <= x <= 8.23 and 0 <= y <= 11.885:
        zone = min(2, int(x * 3 / 8.23)) + (3 if y > 5.485 else 0)
    return dict(kind=kind, target=target, zone=zone, hit=zone == target,
                speed=round(speed, 1), avg_ground_speed_kmh=round(speed, 1),
                x=round(x, 2), depth=round(y, 2),
                t0=times[0], t1=times[1], start=start, bounce=bounce,
                camera_side=camera_side,
                corners=corners.tolist(), method="manual_ground_projection_avg_kmh")


def track(path, body):
    seed = point(body["seed"])
    t = float(body["time"])
    cap = cv2.VideoCapture(str(path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if not (1 <= fps <= 240 and 0 <= t < frame_count / fps):
            raise ValueError("当前帧不可用。")
        first = round(t * fps)
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
        pos_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
        if not (math.isfinite(pos_ms) and abs(pos_ms / 1000.0 - t) <= 0.5):
            cap.set(cv2.CAP_PROP_POS_FRAMES, first)
        points = [[t, *seed]]
        velocity = np.zeros(2)
        missed = 0
        last_t = t
        for i in range(1, min(241, round(fps * 2) + 1)):
            ok, frame = cap.read()
            if not ok:
                break
            h, w = frame.shape[:2]
            if i == 1:
                position = np.array(seed) * [w, h]
                previous = frame
                continue
            gap = missed + 1
            prediction = position + velocity * gap
            radius = int(max(26, max(w, h) * .068 * 30 / fps) * (1 + .35 * missed))
            left, top = np.maximum(0, prediction.astype(int) - radius)
            right, bottom = np.minimum([w, h], prediction.astype(int) + radius)
            if right <= left or bottom <= top:
                break
            roi = frame[top:bottom, left:right]
            delta = cv2.absdiff(roi, previous[top:bottom, left:right])
            previous = frame
            yellow = cv2.inRange(cv2.cvtColor(roi, cv2.COLOR_BGR2HSV), HSV_LOW, HSV_HIGH)
            mask = cv2.bitwise_and(yellow, cv2.threshold(cv2.cvtColor(delta, cv2.COLOR_BGR2GRAY), 16, 255, cv2.THRESH_BINARY)[1])
            candidates = []
            for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
                x, y, a, b = cv2.boundingRect(contour)
                if a * b < 4 or max(a, b) > max(16, w * .034) or max(a, b) > 6 * min(a, b):
                    continue
                center = np.array([left + x + a / 2, top + y + b / 2])
                step_vec = center - position
                if np.linalg.norm(step_vec) <= 1:
                    continue
                distance = np.linalg.norm(center - prediction)
                # Allow upward bounce reversal when ball was descending
                if velocity[1] > 1.5 and step_vec[1] < 0:
                    bounce_pred = position + np.array([velocity[0], -0.65 * velocity[1]]) * gap
                    distance = min(distance, np.linalg.norm(center - bounce_pred) + 2.0)
                if distance <= radius:
                    candidates.append((distance, center))
            if not candidates:
                missed += 1
                if missed >= 4:
                    break
                continue
            center = min(candidates, key=lambda item: item[0])[1]
            velocity = (center - position) / gap
            position = center
            missed = 0
            cur_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
            cur_t = (cur_ms / 1000.0) if (math.isfinite(cur_ms) and cur_ms / 1000.0 > last_t) else ((first + i - 1) / fps)
            last_t = cur_t
            points.append([round(cur_t, 4), round(float(center[0] / w), 5), round(float(center[1] / h), 5)])
        bounce = next((b[0] for a, b, c in zip(points, points[1:], points[2:])
                       if b[2] - a[2] > .003 and b[2] - c[2] > .003 and b[0] - t > .08), None)
        return {"points": points, "candidate": bounce}
    finally:
        cap.release()
