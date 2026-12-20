"""Short, user-seeded yellow-ball tracks and ground-plane measurements."""
import cv2
import numpy as np


def point(pair):
    x, y = map(float, pair)
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise ValueError("请在画面内标记。")
    return [x, y]


def measure(body):
    corners = np.float32([point(p) for p in body["corners"]])
    if len(corners) != 4 or not cv2.isContourConvex(corners) or cv2.contourArea(corners) < .015:
        raise ValueError("请按顺序标记四个单打场角，确保场地完整可见。")
    court = np.float32([[0,0], [8.23,0], [8.23,23.77], [0,23.77]])
    transform = cv2.getPerspectiveTransform(corners, court)
    start, bounce = point(body["start"]), point(body["bounce"])
    times = [float(body[k]) for k in ("t0", "t1")]
    duration = times[1] - times[0]
    if not (0 <= times[0] and .08 <= duration <= 5):
        raise ValueError("请检查出球与第一次落地时刻，间隔应在 0.08 至 5 秒内。")
    for p in [start, bounce]:
        if abs(transform[2] @ [*p,1]) < .0001:
            raise ValueError("标记超出可测范围。")
    origin, landing = cv2.perspectiveTransform(np.float32([[start,bounce]]), transform)[0]
    if not all(-6 <= x <= 14.23 and -9 <= y <= 32.77 for x,y in [origin, landing]):
        raise ValueError("投影位置异常，请检查机位和场角顺序。")
    speed = float(np.linalg.norm(origin-landing)) * 3.6 / duration
    if not 1 <= speed <= 300:
        raise ValueError("速度超出合理范围，请复核时间和机位。")
    kind = body["kind"]
    target = int(body["target"])
    if kind not in ("feed", "return") or target not in range(6):
        raise ValueError("请选择来球或回球和目标区。")
    x, y = map(float, landing)
    if kind == "feed":
        y = 23.77 - y
    x, y = round(x, 4), round(y, 4)
    zone = None
    if 0 <= x <= 8.23 and 0 <= y <= 11.885:
        zone = min(2,int(x*3/8.23)) + (3 if y > 5.485 else 0)
    return dict(kind=kind, target=target, zone=zone, hit=zone==target,
                speed=round(speed,1), x=round(x,2), depth=round(y,2),
                t0=times[0], t1=times[1], start=start, bounce=bounce,
                corners=corners.tolist(), method="manual_ground_projection_avg_kmh")


def track(path, body):
    seed = point(body["seed"])
    t = float(body["time"])
    cap = cv2.VideoCapture(str(path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not (1 <= fps <= 240 and 0 <= t < cap.get(cv2.CAP_PROP_FRAME_COUNT)/fps):
            raise ValueError("当前帧不可用。")
        first = round(t*fps)
        cap.set(cv2.CAP_PROP_POS_FRAMES, first)
        points = [[t,*seed]]
        velocity = np.zeros(2)
        missed = 0
        for i in range(1, min(241,round(fps*2)+1)):
            ok, frame = cap.read()
            if not ok:
                break
            h,w = frame.shape[:2]
            if i == 1:
                position = np.array(seed)*[w,h]
                previous = frame
                continue
            gap = missed+1
            prediction = position + velocity*gap
            radius = int(max(25, max(w,h)*.065*30/fps)*(1+.35*missed))
            left, top = np.maximum(0, prediction.astype(int)-radius)
            right, bottom = np.minimum([w,h], prediction.astype(int)+radius)
            if right <= left or bottom <= top:
                break
            roi = frame[top:bottom,left:right]
            delta = cv2.absdiff(roi, previous[top:bottom,left:right])
            previous = frame
            yellow = cv2.inRange(cv2.cvtColor(roi,cv2.COLOR_BGR2HSV),(18,55,100),(52,255,255))
            mask = cv2.bitwise_and(yellow,cv2.threshold(cv2.cvtColor(delta,cv2.COLOR_BGR2GRAY),16,255,cv2.THRESH_BINARY)[1])
            candidates = []
            for contour in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
                x,y,a,b = cv2.boundingRect(contour)
                if a*b < 4 or max(a,b)>max(14,w*.032) or max(a,b)>5*min(a,b):
                    continue
                center = np.array([left+x+a/2,top+y+b/2])
                distance = np.linalg.norm(center-prediction)
                if distance <= radius and np.linalg.norm(center-position)>1:
                    candidates.append((distance,center))
            if not candidates:
                missed += 1
                if missed >= 3:
                    break
                continue
            center = min(candidates,key=lambda item:item[0])[1]
            velocity = (center-position)/gap
            position = center
            missed = 0
            points.append([(first+i-1)/fps,center[0]/w,center[1]/h])
        bounce = next((b[0] for a,b,c in zip(points,points[1:],points[2:])
                       if b[2]-a[2]>.002 and b[2]-c[2]>.002 and b[0]-t>.1),None)
        return {"points":points,"candidate":bounce}
    finally:
        cap.release()
