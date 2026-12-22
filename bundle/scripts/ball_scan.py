"""Motion and colour based candidate finder for fixed-camera recordings."""
import math

import cv2

HSV_LOW = (18, 52, 105)
HSV_HIGH = (52, 255, 255)


def detections(frame, previous, prev2=None):
    """Detect isolated moving yellow-green ball candidates (supports 3-frame diff)."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    yellow = cv2.inRange(hsv, HSV_LOW, HSV_HIGH)
    diff1 = cv2.cvtColor(cv2.absdiff(frame, previous), cv2.COLOR_BGR2GRAY)
    m1 = cv2.threshold(diff1, 16, 255, cv2.THRESH_BINARY)[1]
    if prev2 is not None:
        diff2 = cv2.cvtColor(cv2.absdiff(frame, prev2), cv2.COLOR_BGR2GRAY)
        m2 = cv2.threshold(diff2, 16, 255, cv2.THRESH_BINARY)[1]
        motion_mask = cv2.bitwise_and(m1, m2)
    else:
        motion_mask = m1
    active = cv2.bitwise_and(yellow, motion_mask)
    contours = cv2.findContours(active, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    boxes = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        area = w * h
        if area < 4 or max(w, h) > 36 or max(w, h) > 6 * min(w, h):
            continue
        # Exclude patches attached to larger clothing, lines and painted overlays.
        border = max(3, max(w, h) // 2)
        patch = yellow[max(0, y - border):y + h + border, max(0, x - border):x + w + border]
        if cv2.countNonZero(patch) > 1.8 * area + 4:
            continue
        # Score by compactness & yellow fill ratio so true balls rank above random noise.
        fill = cv2.countNonZero(active[y:y + h, x:x + w]) / max(area, 1)
        aspect_penalty = min(w, h) / max(w, h)
        score = fill * (0.6 + 0.4 * aspect_penalty)
        boxes.append((score, x + w / 2, y + h / 2))
    # Clothing and skeleton overlays produce clouds of tiny yellow fragments.
    # A free-flying ball is normally the only yellow moving object in its neighbourhood.
    radius = max(26, max(frame.shape[:2]) * .047)
    isolated = []
    for score, x, y in boxes:
        neighbours = sum(abs(x - ox) <= radius and abs(y - oy) <= radius
                         for _, ox, oy in boxes if (ox, oy) != (x, y))
        if neighbours < 3:
            isolated.append((score, x, y))
    isolated.sort(key=lambda item: -item[0])
    return [(x, y) for _, x, y in isolated[:24]]


def extend(tracks, centers, t, size):
    # Assign each detection at most once. Allow an abrupt vertical reversal at a bounce.
    pairs = []
    for index, path in enumerate(tracks):
        last, x, y = path[-1]
        dt = t - last
        if dt <= 1e-4:
            continue
        vx = vy = 0.0
        if len(path) > 1:
            earlier, px, py = path[-2]
            prev_dt = max(last - earlier, 1e-4)
            vx, vy = (x - px) / prev_dt, (y - py) / prev_dt
        for i, (cx, cy) in enumerate(centers):
            dx, dy = cx - x, cy - y
            distance = math.hypot(dx, dy)
            if distance < 1 or distance > size * 2.5 * dt + 5:
                continue
            error = math.hypot(dx - vx * dt, dy - vy * dt)
            if vy > 0 and dy < 0:
                error = min(error, math.hypot(dx - vx * dt, dy + .7 * vy * dt) + 3)
            if len(path) == 1 or error < 6 + size * .85 * dt:
                pairs.append((error, index, i))
    assigned, taken = set(), set()
    for _, index, i in sorted(pairs):
        if index not in assigned and i not in taken:
            tracks[index].append((t, *centers[i]))
            assigned.add(index)
            taken.add(i)
    tracks.extend([[(t, *center)] for i, center in enumerate(centers) if i not in taken])


def smooth(segment):
    start, x, y = segment[0]
    end, x1, y1 = segment[-1]
    span = end - start
    if span <= 1e-4:
        return False
    dx, dy = x1 - x, y1 - y
    distance = math.hypot(dx, dy)
    if distance < 8:
        return False
    for t, px, py in segment[1:-1]:
        fraction = (t - start) / span
        error = math.hypot(px - x - dx * fraction, py - y - dy * fraction)
        if error > 2 + distance * .18:
            return False
    return True


def turns(path, width, height):
    for index in range(3, len(path) - 3):
        t, x, y = path[index]
        window = path[index - 3:index + 4]
        if max(p[2] for p in window) > y or window[-1][0] - window[0][0] > .50:
            continue
        rise = min(y - window[0][2], y - window[-1][2])
        if rise < max(4, height * .008) or y < height * .12:
            continue
        # Reject horizontal U-turns (e.g. racket strikes), allow straight camera-axis bounces.
        if (window[0][1] - x) * (window[-1][1] - x) > 16:
            continue
        if not smooth(window[:4]) or not smooth(window[3:]):
            continue
        points = [[round(s, 4), round(a / width, 5), round(b / height, 5)]
                  for s, a, b in path[max(0, index - 40):index + 16] if t - 1.3 <= s <= t + .5]
        yield dict(t=round(t, 4), xy=[x / width, y / height], points=points,
                   quality="较强" if len(points) >= 12 and rise > height * .025 else "一般")


def scan(source, progress):
    cap = cv2.VideoCapture(str(source))
    tracks, events = [], []
    previous = None
    prev2 = None
    last = -1.0
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if not 1 <= fps <= 300:
            raise ValueError("无法读取帧率。")
        index = 0
        min_step = 0.015  # Preserve up to ~60fps temporal precision for bounce timing
        while cap.grab():
            index += 1
            t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
            if not math.isfinite(t) or t <= last:
                t = (index - 1) / fps
            if last >= 0 and t - last < min_step:
                continue
            ok, frame = cap.retrieve()
            if not ok:
                continue
            last = t
            size = max(frame.shape[:2])
            if size > 960:
                frame = cv2.resize(frame, None, fx=960 / size, fy=960 / size, interpolation=cv2.INTER_AREA)
            height, width = frame.shape[:2]
            if previous is not None:
                active = []
                for path in tracks:
                    if t - path[-1][0] > max(.14, 3.5 / fps):
                        events.extend(turns(path, width, height))
                    else:
                        active.append(path)
                tracks = active
                extend(tracks, detections(frame, previous, prev2), t, max(width, height))
            prev2 = previous
            previous = frame
            if count > 0:
                progress(min(1.0, index / count))
        if previous is None:
            raise ValueError("未能解码原片。")
        for path in tracks:
            events.extend(turns(path, width, height))
    finally:
        cap.release()
    result = []
    for event in sorted(events, key=lambda e: e["t"]):
        if result and event["t"] - result[-1]["t"] < .25:
            if len(event["points"]) > len(result[-1]["points"]):
                result[-1] = event
        else:
            result.append(event)
    return result
