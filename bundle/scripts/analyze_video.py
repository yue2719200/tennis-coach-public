#!/usr/bin/env python3
"""Rate My Tennis - step 1: turn a tennis video into evidence an LLM can look at.

What it does
  1. Scans the video with a pose model and finds every swing (racket-hand speed peaks).
  2. For up to --max-swings swings: re-runs pose on a zoomed crop of the player,
     caches the frames, computes body metrics, and writes a labelled filmstrip.
  3. Writes analysis.json (all numbers) + overview.jpg (one contact frame per swing).

Fallback: if mediapipe is not installed, swings are found from raw image motion and
filmstrips are written without skeletons or metrics (the LLM then judges by eye).

Usage
  python analyze_video.py VIDEO --out OUT_DIR [--hand auto|right|left]
                          [--max-swings 24] [--roi x1,y1,x2,y2] [--start S] [--end S]
"""
import argparse
import image_files
from pathlib import Path
import os
os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
import json
import math
import os
import sys
import threading
import time

import cv2
import numpy as np

_MODEL_BYTES_CACHE = {}
_LR_PAIRS = ((11, 12), (13, 14), (15, 16), (23, 24), (25, 26), (27, 28), (29, 30), (31, 32))

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_CANDIDATES = [
    os.path.join(HERE, "..", "assets", "pose_landmarker_full.task"),
    os.path.join(HERE, "pose_landmarker_full.task"),
    os.path.join(os.getcwd(), "pose_landmarker_full.task"),
]

LM = {
    "nose": 0, "left_shoulder": 11, "right_shoulder": 12, "left_elbow": 13, "right_elbow": 14,
    "left_wrist": 15, "right_wrist": 16, "left_hip": 23, "right_hip": 24, "left_knee": 25,
    "right_knee": 26, "left_ankle": 27, "right_ankle": 28, "left_heel": 29, "right_heel": 30,
    "left_foot": 31, "right_foot": 32,
}
BONES = [
    (11, 12), (11, 13), (13, 15), (12, 14), (14, 16), (11, 23), (12, 24), (23, 24),
    (23, 25), (25, 27), (24, 26), (26, 28), (27, 31), (28, 32), (27, 29), (28, 30),
]


def _load_model_bytes(model_path):
    key = os.path.abspath(str(model_path))
    data = _MODEL_BYTES_CACHE.get(key)
    if data is None:
        data = Path(key).read_bytes()
        _MODEL_BYTES_CACHE[key] = data
    return data


# ----------------------------------------------------------------------------- pose backend
class PoseBackend:
    """Wraps whichever mediapipe API is available. detect(bgr) -> (img_pts[33,3], world[33,3]) or None.
    img_pts columns: x, y in pixels of the given image, visibility 0..1."""

    def __init__(self, running_mode="image", delegate="auto", num_poses=1):
        self.kind = None
        self._impl = None
        self.running_mode = "video" if str(running_mode).lower() == "video" else "image"
        self.delegate = "cpu"
        self.num_poses = max(1, int(num_poses or 1))
        self._last_ts_ms = -1
        try:
            import mediapipe as mp
        except Exception as e:  # noqa: BLE001
            self.error = "mediapipe not importable: %s" % e
            return
        self.mp = mp
        model = next((p for p in MODEL_CANDIDATES if os.path.exists(p)), None)
        try:
            if model is None:
                raise RuntimeError("pose_landmarker_full.task not found")
            from mediapipe.tasks import python as mpp
            from mediapipe.tasks.python import vision
            model_bytes = _load_model_bytes(model)
            mode_enum = vision.RunningMode.VIDEO if self.running_mode == "video" else vision.RunningMode.IMAGE
            delegate_req = str(delegate or "auto").lower()
            try_gpu = (delegate_req == "gpu") or (delegate_req == "auto" and os.name != "nt" and sys.platform.startswith("linux"))
            last_err = None
            if try_gpu and hasattr(mpp.BaseOptions, "Delegate") and hasattr(mpp.BaseOptions.Delegate, "GPU"):
                try:
                    opts = vision.PoseLandmarkerOptions(
                        base_options=mpp.BaseOptions(
                            model_asset_buffer=model_bytes,
                            delegate=mpp.BaseOptions.Delegate.GPU,
                        ),
                        running_mode=mode_enum, num_poses=self.num_poses,
                        min_pose_detection_confidence=0.4, min_pose_presence_confidence=0.4,
                        min_tracking_confidence=0.4)
                    self._impl = vision.PoseLandmarker.create_from_options(opts)
                    self.kind = "tasks"
                    self.delegate = "gpu"
                except Exception as exc_gpu:  # noqa: BLE001
                    last_err = exc_gpu
            if self._impl is None:
                base_kwargs = {"model_asset_buffer": model_bytes}
                if hasattr(mpp.BaseOptions, "Delegate") and hasattr(mpp.BaseOptions.Delegate, "CPU"):
                    base_kwargs["delegate"] = mpp.BaseOptions.Delegate.CPU
                opts = vision.PoseLandmarkerOptions(
                    base_options=mpp.BaseOptions(**base_kwargs),
                    running_mode=mode_enum, num_poses=self.num_poses,
                    min_pose_detection_confidence=0.4, min_pose_presence_confidence=0.4,
                    min_tracking_confidence=0.4)
                self._impl = vision.PoseLandmarker.create_from_options(opts)
                self.kind = "tasks"
                self.delegate = "cpu"
                if last_err is not None and delegate_req == "gpu":
                    self.gpu_fallback_error = str(last_err)
        except Exception as e_tasks:  # noqa: BLE001
            try:
                self._impl = mp.solutions.pose.Pose(
                    static_image_mode=(self.running_mode != "video"),
                    model_complexity=1,
                    min_detection_confidence=0.4,
                    min_tracking_confidence=0.4,
                )
                self.kind = "solutions"
                self.delegate = "cpu"
            except Exception as e_sol:  # noqa: BLE001
                self.error = "tasks API: %s; solutions API: %s" % (e_tasks, e_sol)

    def close(self):
        if self._impl is not None and hasattr(self._impl, "close"):
            try:
                self._impl.close()
            except Exception:  # noqa: BLE001
                pass
        self._impl = None

    def detect_all(self, bgr, timestamp_ms=None):
        if self._impl is None:
            return []
        h, w = bgr.shape[:2]
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        out = []
        if self.kind == "tasks":
            mp_img = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb)
            if self.running_mode == "video":
                ts = int(timestamp_ms) if timestamp_ms is not None else (self._last_ts_ms + 33)
                if ts <= self._last_ts_ms:
                    ts = self._last_ts_ms + 1
                self._last_ts_ms = ts
                res = self._impl.detect_for_video(mp_img, ts)
            else:
                res = self._impl.detect(mp_img)
            if not res.pose_landmarks:
                return []
            worlds = res.pose_world_landmarks or []
            for idx_p, lm in enumerate(res.pose_landmarks):
                wl = worlds[idx_p] if idx_p < len(worlds) else lm
                img = np.array([[p.x * w, p.y * h, getattr(p, "visibility", 1.0) or 0.0] for p in lm], dtype=np.float32)
                world = np.array([[p.x, p.y, p.z] for p in wl], dtype=np.float32)
                out.append((img, world))
        else:
            res = self._impl.process(rgb)
            if not res.pose_landmarks:
                return []
            lm, wl = res.pose_landmarks.landmark, res.pose_world_landmarks.landmark
            img = np.array([[p.x * w, p.y * h, getattr(p, "visibility", 1.0) or 0.0] for p in lm], dtype=np.float32)
            world = np.array([[p.x, p.y, p.z] for p in wl], dtype=np.float32)
            out.append((img, world))
        return out

    def detect(self, bgr, timestamp_ms=None):
        items = self.detect_all(bgr, timestamp_ms=timestamp_ms)
        return items[0] if items else None


class _PoseLockTracker:
    """Locks onto one player across multi-person frames using hip trajectory + torso scale."""

    def __init__(self, anchor=None):
        self.anchor = tuple(anchor) if anchor is not None else None
        self.missed = 0

    @staticmethod
    def _summary(img):
        hips_vis = float(min(img[23, 2], img[24, 2]))
        if hips_vis >= 0.25:
            center = (img[23, :2] + img[24, :2]) / 2.0
        else:
            center = (img[11, :2] + img[12, :2]) / 2.0
        tl = max(torso_len(img), 12.0)
        vis = float(np.mean(img[[11, 12, 23, 24], 2]))
        return float(center[0]), float(center[1]), tl, vis

    def select(self, candidates, frame_w, frame_h):
        if not candidates:
            self.missed += 1
            return None
        fw = max(float(frame_w), 1.0)
        if self.anchor is None:
            best = max(
                candidates,
                key=lambda item: (
                    (lambda cx, cy, tl, vis: tl * max(vis, 0.25) * (1.0 - 0.35 * abs(cx / fw - 0.5)))(
                        *self._summary(item[0])
                    )
                ),
            )
            cx, cy, tl, _ = self._summary(best[0])
            self.anchor = (cx, cy, tl)
            self.missed = 0
            return best

        ax, ay, at = self.anchor
        scored = []
        for item in candidates:
            cx, cy, tl, vis = self._summary(item[0])
            norm_dist = math.hypot(cx - ax, cy - ay) / max(at, 20.0)
            scale_pen = abs(math.log(max(tl, 8.0) / max(at, 8.0)))
            cost = norm_dist + 0.9 * scale_pen + 0.6 * (1.0 - vis)
            scored.append((cost, norm_dist, scale_pen, cx, cy, tl, item))
        scored.sort(key=lambda row: row[0])
        _, norm_dist, scale_pen, cx, cy, tl, best = scored[0]
        # Reject sudden jumps to a bystander/background player unless target has been absent for >= 10 frames.
        if self.missed < 10 and norm_dist > 4.2 and (len(candidates) == 1 or scale_pen > 0.65):
            self.missed += 1
            return None
        alpha = 0.35 if self.missed < 3 else 0.70
        self.anchor = (
            ax + alpha * (cx - ax),
            ay + alpha * (cy - ay),
            at + alpha * (tl - at),
        )
        self.missed = 0
        return best


def _stabilize_lr_sequence(P, Wd):
    """Dampen single-frame or brief rear-camera left/right landmark swaps."""
    P = P.copy()
    Wd = Wd.copy()
    if len(P) < 2:
        return P, Wd
    for k in range(1, len(P)):
        prev, cur = P[k - 1], P[k]
        if min(float(prev[11, 2]), float(prev[12, 2]), float(cur[11, 2]), float(cur[12, 2])) < 0.35:
            continue
        if min(float(prev[23, 2]), float(prev[24, 2]), float(cur[23, 2]), float(cur[24, 2])) < 0.35:
            continue
        tl = max(torso_len(prev), torso_len(cur), 12.0)
        sh_span = float(np.linalg.norm(prev[11, :2] - prev[12, :2]))
        hip_span = float(np.linalg.norm(prev[23, :2] - prev[24, :2]))
        # Skip pure side-on profiles where left and right overlap tightly.
        if max(sh_span, hip_span) < 0.25 * tl:
            continue
        stay = (
            float(np.linalg.norm(cur[11, :2] - prev[11, :2]))
            + float(np.linalg.norm(cur[12, :2] - prev[12, :2]))
            + float(np.linalg.norm(cur[23, :2] - prev[23, :2]))
            + float(np.linalg.norm(cur[24, :2] - prev[24, :2]))
        )
        swap = (
            float(np.linalg.norm(cur[11, :2] - prev[12, :2]))
            + float(np.linalg.norm(cur[12, :2] - prev[11, :2]))
            + float(np.linalg.norm(cur[23, :2] - prev[24, :2]))
            + float(np.linalg.norm(cur[24, :2] - prev[23, :2]))
        )
        if stay > 0.35 * tl and swap < 0.58 * stay:
            for a, b in _LR_PAIRS:
                P[k, [a, b]] = P[k, [b, a]]
                Wd[k, [a, b]] = Wd[k, [b, a]]
    return P, Wd


# ----------------------------------------------------------------------------- geometry helpers
def angle3(a, b, c):
    """Angle ABC in degrees (works for 2D or 3D points)."""
    v1, v2 = np.asarray(a, float) - np.asarray(b, float), np.asarray(c, float) - np.asarray(b, float)
    n = np.linalg.norm(v1) * np.linalg.norm(v2)
    if n < 1e-9:
        return float("nan")
    return float(np.degrees(np.arccos(np.clip(np.dot(v1, v2) / n, -1, 1))))


def torso_len(img):
    ms = (img[11, :2] + img[12, :2]) / 2
    mh = (img[23, :2] + img[24, :2]) / 2
    return float(np.linalg.norm(ms - mh))


def find_peaks(y, min_height, min_dist):
    """Indices of local maxima >= min_height, at least min_dist samples apart (keeps the taller)."""
    idx = [i for i in range(1, len(y) - 1) if y[i] >= min_height and y[i] >= y[i - 1] and y[i] > y[i + 1]]
    idx.sort(key=lambda i: -y[i])
    keep = []
    for i in idx:
        if all(abs(i - k) >= min_dist for k in keep):
            keep.append(i)
    return sorted(keep)


def smooth(y, k=3):
    arr = np.asarray(y, float)
    if len(arr) < 3 or k <= 1:
        return arr
    k = min(int(k), len(arr))
    if k % 2 == 0:
        k = max(1, k - 1)
    pad = k // 2
    padded = np.pad(arr, (pad, pad), mode="edge")
    return np.convolve(padded, np.ones(k) / k, mode="valid")


def smooth_time(t, y, window_s=0.075):
    """FPS-independent edge-padded triangular smoothing over a time window."""
    arr = np.asarray(y, float)
    if len(arr) < 3:
        return arr
    dts = np.diff(np.asarray(t, float))
    pos = dts[(dts > 1e-4) & (dts <= 0.25)]
    if not len(pos):
        return smooth(arr, 3)
    dt = float(np.median(pos))
    k = max(3, int(round(window_s / dt)))
    if k % 2 == 0:
        k += 1
    k = min(k, len(arr) if len(arr) % 2 == 1 else len(arr) - 1)
    if k < 3:
        return arr
    half = k // 2
    weights = np.concatenate([np.arange(1, half + 2), np.arange(half, 0, -1)]).astype(float)
    weights /= weights.sum()
    padded = np.pad(arr, (half, half), mode="edge")
    return np.convolve(padded, weights, mode="valid")


def r1(x, nd=1):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), nd)


# ----------------------------------------------------------------------------- video io
def open_video(path):
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        sys.exit("ERROR: cannot open video %s (try converting to .mp4 / H.264)" % path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if not (5 <= fps <= 480):
        fps = 30.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    return cap, fps, n


def fit(img, long_side):
    h, w = img.shape[:2]
    s = long_side / max(h, w)
    if s >= 1:
        return img, 1.0
    return cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA), s


def apply_roi(frame, roi):
    if not roi:
        return frame
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = roi
    return frame[int(y1 * h):int(y2 * h), int(x1 * w):int(x2 * w)]


# ----------------------------------------------------------------------------- audio (optional)
def audio_onsets(path):
    """Times (s) of sharp sounds (ball impacts, bounces). Needs ffmpeg; returns [] if unavailable."""
    import shutil
    import subprocess
    exe = shutil.which("ffmpeg")
    if not exe:
        try:
            import imageio_ffmpeg
            exe = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:  # noqa: BLE001
            return []
    sr, hop = 16000, 80
    try:
        raw = subprocess.run([exe, "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
                             capture_output=True, timeout=300).stdout
    except Exception:  # noqa: BLE001
        return []
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
    if len(x) < sr:
        return []
    x = np.diff(x, prepend=0)  # crude high-pass: impacts are clicks
    n = len(x) // hop
    env = np.sqrt((x[:n * hop].reshape(n, hop) ** 2).mean(1))
    flux = np.concatenate([[0], np.maximum(0, env[1:] - env[:-1])])
    thr = np.percentile(flux, 99.5)
    if thr <= 0:
        return []
    out = []
    for i in range(1, n - 1):
        if flux[i] > thr and flux[i] >= flux[i - 1] and flux[i] > flux[i + 1]:
            if out and (i - out[-1]) * hop / sr < 0.08:
                if flux[i] > flux[out[-1]]:
                    out[-1] = i
            else:
                out.append(i)
    return [i * hop / sr for i in out]


# ----------------------------------------------------------------------------- live preview
def _screen_angle(a, b, c):
    v1 = np.asarray(a, float)[:2] - np.asarray(b, float)[:2]
    v2 = np.asarray(c, float)[:2] - np.asarray(b, float)[:2]
    den = np.linalg.norm(v1) * np.linalg.norm(v2)
    if den < 1e-6:
        return None
    return round(float(np.degrees(np.arccos(np.clip(np.dot(v1, v2) / den, -1, 1)))), 1)


def _live_angles(pose):
    if pose is None:
        return {}
    def at(a, b, c):
        return _screen_angle(pose[a], pose[b], pose[c])
    ms = (pose[11][:2] + pose[12][:2]) / 2
    mh = (pose[23][:2] + pose[24][:2]) / 2
    trunk = round(float(np.degrees(np.arctan2(abs(ms[0] - mh[0]), max(abs(mh[1] - ms[1]), 1.0)))), 1)
    return {
        "elbow_left": at(11, 13, 15), "elbow_right": at(12, 14, 16),
        "knee_left": at(23, 25, 27), "knee_right": at(24, 26, 28),
        "trunk_lean": trunk,
    }


def _write_live_json(live_dir, payload):
    if not live_dir:
        return
    path = Path(live_dir) / "live.json"
    tmp = Path(live_dir) / "live.tmp.json"
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _write_live_preview(live_dir, frame, pose, hand, payload):
    if not live_dir:
        return
    try:
        preview = frame.copy()
        if pose is not None:
            draw_skeleton(preview, pose, hand)
        h, w = preview.shape[:2]
        if max(h, w) > 720:
            s = 720.0 / max(h, w)
            preview = cv2.resize(preview, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
        tmp = Path(live_dir) / "live.tmp.jpg"
        image_files.write_image(str(tmp), preview, [cv2.IMWRITE_JPEG_QUALITY, 78])
        os.replace(tmp, Path(live_dir) / "live.jpg")
        _write_live_json(live_dir, payload)
    except OSError:
        pass


# ----------------------------------------------------------------------------- pass 1: scan
def scan(path, backend, args, live_dir=None):
    """Return (fps, per-sample records, frame size). One record per sampled frame."""
    cap, fps, n = open_video(path)
    stride = max(1, int(round(fps / args.scan_fps)))
    f0, f1 = int(args.start * fps), (int(args.end * fps) if args.end else 10 ** 12)
    recs, i, prev_small, size = [], -1, None, None
    orig_size, tracking, detected_count, last_live, live_seq = None, [], 0, 0.0, 0
    t0 = time.time()
    scan_backend = None
    owns_scan_backend = False
    if backend and backend.kind:
        if backend._impl is not None and backend.running_mode == "video" and getattr(backend, "num_poses", 1) >= 2:
            scan_backend = backend
        else:
            scan_backend = PoseBackend(running_mode="video", delegate=getattr(args, "delegate", "auto"), num_poses=3)
            if scan_backend.kind:
                owns_scan_backend = True
            else:
                scan_backend = backend
    lock_tracker = _PoseLockTracker()
    try:
        while True:
            ok = cap.grab()
            if not ok:
                break
            i += 1
            if i < f0 or i % stride:
                continue
            if i > f1:
                break
            ok, frame = cap.retrieve()
            if not ok:
                continue
            if orig_size is None:
                orig_size = frame.shape[1], frame.shape[0]
            frame = apply_roi(frame, args.roi)
            size = frame.shape[1], frame.shape[0]
            rec = {"f": i, "pose": None, "motion": 0.0}
            if scan_backend and scan_backend.kind:
                small, s = fit(frame, 640)
                cands = scan_backend.detect_all(small, timestamp_ms=int(round(i * 1000.0 / fps)))
                det = lock_tracker.select(cands, small.shape[1], small.shape[0])
                if det is not None:
                    img, world = det
                    img[:, :2] /= s
                    rec["pose"] = img
                    detected_count += 1
                    if orig_size:
                        ow, oh = orig_size
                        ox1 = int(args.roi[0] * ow) if args.roi else 0
                        oy1 = int(args.roi[1] * oh) if args.roi else 0
                        tracking.append({"f": i, "t": round(i / fps, 3),
                                         "pose": [[round((ox1 + float(p[0])) / ow, 4),
                                                   round((oy1 + float(p[1])) / oh, 4),
                                                   round(float(p[2]), 2)] for p in img]})
            else:
                g = cv2.cvtColor(cv2.resize(frame, (160, 90)), cv2.COLOR_BGR2GRAY)
                if prev_small is not None:
                    rec["motion"] = float(np.mean(cv2.absdiff(g, prev_small) > 25))
                prev_small = g
            recs.append(rec)
            if live_dir and (time.time() - last_live >= 0.25):
                last_live = time.time()
                live_seq += 1
                duration_s = round(n / fps, 1) if n else 0.0
                progress = min(0.72, 0.04 + 0.68 * i / max(n, 1)) if n else 0.3
                hand_live = args.hand if args.hand in ("left", "right") else "right"
                payload = {
                    "stage": "scan", "progress": round(progress, 3),
                    "live_seq": live_seq,
                    "time_s": round(i / fps, 2), "duration_s": duration_s,
                    "frame": i, "total_frames": n, "detected": detected_count,
                    "samples": len(recs), "detection_rate": round(detected_count / len(recs), 2),
                    "angles": _live_angles(rec["pose"]),
                }
                _write_live_preview(live_dir, frame, rec["pose"], hand_live, payload)
            if len(recs) % 300 == 0:
                print("  scanned %.0fs of video (%.0fs elapsed)" % (i / fps, time.time() - t0), flush=True)
    finally:
        cap.release()
        if owns_scan_backend and scan_backend is not None:
            scan_backend.close()
    if live_dir and orig_size:
        try:
            payload = {"version": 1, "fps": round(fps, 2), "frame_size": list(orig_size),
                       "roi": list(args.roi) if args.roi else None, "samples": tracking}
            (Path(live_dir) / "tracking.json").write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        except OSError:
            pass
    return fps, stride, recs, size


def detect_swings(fps, stride, recs, hand, onsets=()):
    """Find swing candidates. Returns (hand, list of dict(f=peak frame, speed=...))."""
    dt = stride / fps
    have_pose = any(r["pose"] is not None for r in recs)
    if not have_pose:
        m = smooth([r["motion"] for r in recs], 3)
        if len(m) < 5 or m.max() <= 0:
            return hand if hand != "auto" else "right", []
        med, p90 = np.median(m), np.percentile(m, 90)
        thr = med + 0.8 * (p90 - med)
        ons = np.asarray(onsets, float)
        out = []
        for i in find_peaks(m, thr, max(1, int(0.9 / dt))):
            t_pk, f = recs[i]["f"] / fps, recs[i]["f"]
            snd = False
            if len(ons):  # with audio, keep only motion bursts that coincide with an impact sound
                d = ons - t_pk
                ok = np.where((d >= -0.3) & (d <= 0.4))[0]
                if not len(ok):
                    continue
                f, snd = int(round(float(ons[ok[np.argmin(np.abs(d[ok]))]]) * fps)), True
            out.append({"f": f, "speed": float(m[i]), "sound": snd})
        return (hand if hand != "auto" else "right"), out

    speeds = {}
    for side, wi in (("left", 15), ("right", 16)):
        sp = np.zeros(len(recs))
        for k in range(1, len(recs)):
            a, b = recs[k - 1]["pose"], recs[k]["pose"]
            if a is None or b is None:
                continue
            tl = (torso_len(a) + torso_len(b)) / 2
            if tl < 8 or min(a[wi, 2], b[wi, 2]) < 0.3:
                continue
            sp[k] = np.linalg.norm(b[wi, :2] - a[wi, :2]) / tl / dt  # torso-lengths per second
        speeds[side] = np.minimum(sp, 40)  # clip tracking glitches
    conf = "given"
    if hand == "auto":
        score = {side: float(np.percentile(speeds[side], 97)) for side in speeds}
        hand = max(score, key=score.get)
        ratio = score[hand] / max(min(score.values()), 1e-6)
        # two-handed strokes move both wrists alike, so a small margin means "check by eye"
        conf = "high" if ratio > 1.5 else ("medium" if ratio > 1.2 else "low")
    detect_swings.hand_confidence = conf
    # two hands on the racket (or the racket hand hidden behind the body): the other wrist tells the same story
    other = "left" if hand == "right" else "right"
    wi = 15 if hand == "left" else 16
    joined = np.zeros(len(recs), bool)
    for k, r in enumerate(recs):
        p = r["pose"]
        if p is not None:
            joined[k] = (np.linalg.norm(p[15, :2] - p[16, :2]) < 0.45 * max(torso_len(p), 1.0)) or p[wi, 2] < 0.3
    joined = np.convolve(joined, np.ones(3), mode="same") > 0
    sp = smooth(np.where(joined, np.maximum(speeds[hand], speeds[other]), speeds[hand]), 3)
    strong = np.sort(sp)[-max(5, len(sp) // 50):]
    thr = max(3.5, 0.40 * float(np.median(strong)))
    onsets = np.asarray(onsets, float)
    owi = 16 if wi == 15 else 15
    win_half = max(2, int(round(0.35 / max(dt, 1e-3))))

    def _has_swing_arc(center_idx):
        lo = max(0, center_idx - win_half)
        hi = min(len(recs), center_idx + win_half + 1)
        rel_pts = []
        for k in range(lo, hi):
            p = recs[k]["pose"]
            if p is None:
                continue
            tl = torso_len(p)
            if tl < 8.0:
                continue
            use_w = owi if (p[wi, 2] < 0.3 and p[owi, 2] >= 0.3) else wi
            if p[use_w, 2] < 0.25:
                continue
            msh = (p[11, :2] + p[12, :2]) / 2.0
            rel_pts.append((p[use_w, :2] - msh) / tl)
        if len(rel_pts) < 3:
            return True
        arr = np.asarray(rel_pts, float)
        path_len = float(np.sum(np.linalg.norm(np.diff(arr, axis=0), axis=1)))
        span = float(np.hypot(np.ptp(arr[:, 0]), np.ptp(arr[:, 1])))
        return path_len >= 0.55 or span >= 0.35

    out = []
    # a weaker hand-speed peak still counts when an impact sound confirms it
    for i in find_peaks(sp, 0.6 * thr if len(onsets) else thr, max(1, int(0.78 / dt))):
        t_pk, snd = recs[i]["f"] / fps, None
        if len(onsets):
            d = onsets - t_pk
            ok = np.where((d >= -0.2) & (d <= 0.3))[0]
            if len(ok):
                snd = float(onsets[ok[np.argmin(np.abs(d[ok] - 0.05))]])
        if sp[i] < thr and snd is None:
            continue
        if sp[i] < 1.35 * thr and not _has_swing_arc(i):
            continue
        f = int(round(snd * fps)) if snd is not None else recs[i]["f"]
        out.append({"f": f, "speed": float(sp[i]), "sound": snd is not None})
    return hand, out


def pick_detailed(swings, max_n):
    """Choose which swings get the detailed treatment: spread over time, preferring clean ones."""
    if len(swings) <= max_n:
        return list(range(len(swings)))
    # sound-confirmed swings first, then spread evenly over the session
    pool = [i for i, s in enumerate(swings) if s.get("sound")]
    if len(pool) < max_n:
        pool = list(range(len(swings)))
    buckets = np.array_split(np.array(pool), max_n)
    return [int(max(b, key=lambda i: swings[i]["speed"])) for b in buckets if len(b)]


def crop_box(recs, fps, stride, fpeak, size, pre, post):
    """Fixed crop (x1,y1,x2,y2) containing the player (and racket reach) for the whole swing window."""
    W, H = size
    pts = []
    for r in recs:
        if r["pose"] is not None and fpeak - pre * fps <= r["f"] <= fpeak + post * fps:
            p = r["pose"]
            pts.append(p[p[:, 2] > 0.2][:, :2])
    if not pts or not sum(len(p) for p in pts):
        return 0, 0, W, H
    pts = np.concatenate(pts)
    x1, y1, x2, y2 = pts[:, 0].min(), pts[:, 1].min(), pts[:, 0].max(), pts[:, 1].max()
    bh = y2 - y1
    pad = 0.45 * bh  # racket adds roughly 40% of body height of reach
    x1, x2, y1, y2 = x1 - pad, x2 + pad, y1 - pad, y2 + 0.25 * bh
    # keep aspect ratio between 3:4 and 4:3 so strips tile nicely
    w, h = x2 - x1, y2 - y1
    if w < 0.75 * h:
        cx = (x1 + x2) / 2
        x1, x2 = cx - 0.375 * h, cx + 0.375 * h
    x1, y1, x2, y2 = max(0, int(x1)), max(0, int(y1)), min(W, int(x2)), min(H, int(y2))
    if x2 - x1 < 40 or y2 - y1 < 40:
        return 0, 0, W, H
    return x1, y1, x2, y2


def _seed_crop_anchor(recs, f0, f1, box, crop_size):
    x1, y1, x2, y2 = box
    bw, bh = max(x2 - x1, 1), max(y2 - y1, 1)
    scale = min(1.0, float(crop_size) / max(bw, bh))
    pts, tls = [], []
    for r in recs:
        if r["pose"] is not None and f0 <= r["f"] <= f1:
            p = r["pose"]
            cx, cy, tl, _ = _PoseLockTracker._summary(p)
            pts.append(((cx - x1) * scale, (cy - y1) * scale))
            tls.append(tl * scale)
    if not pts:
        return None
    arr = np.asarray(pts, float)
    return (float(np.median(arr[:, 0])), float(np.median(arr[:, 1])), float(np.median(tls)))


# ----------------------------------------------------------------------------- pass 2: detail
def detail_pass(path, backend, args, fps, swings, detailed, recs, stride, size, out, on_swing_done=None):
    """Extract cropped frames & pose per swing; streams via on_swing_done to keep peak RAM low."""
    pre, post = args.pre, args.post
    jobs = {}
    lock_trackers = {}
    for sid in detailed:
        fpk = swings[sid]["f"]
        f0, f1 = max(0, int(fpk - pre * fps)), int(fpk + post * fps)
        box = crop_box(recs, fps, stride, fpk, size, pre, post)
        jobs[sid] = {"f0": f0, "f1": f1, "sound": swings[sid].get("sound"), "box": box, "frames": []}
        lock_trackers[sid] = _PoseLockTracker(anchor=_seed_crop_anchor(recs, f0, f1, box, args.crop_size))
    cap, _, _ = open_video(path)
    i = -1
    last = max(j["f1"] for j in jobs.values()) if jobs else -1
    fine = max(1, int(round(fps / 60)))  # every frame up to 60 fps
    active_trackers = {}
    free_trackers = []
    finished = set()
    delegate = getattr(args, "delegate", "auto")
    seek_gap = max(60, int(round(2.0 * fps)))
    seek_lead = max(15, int(round(fps)))
    can_seek = True

    def _finish_swing(sid):
        if sid in finished:
            return
        finished.add(sid)
        tr = active_trackers.pop(sid, None)
        if tr is not None and tr is not backend:
            if len(free_trackers) < 2:
                free_trackers.append(tr)
            else:
                tr.close()
        if on_swing_done is not None:
            on_swing_done(sid, jobs[sid])
            jobs[sid]["frames"].clear()

    try:
        while i < last:
            pending_sids = [sid for sid in detailed if sid not in finished]
            if not pending_sids:
                break
            # Fast-seek across long idle stretches between swings when supported cleanly by the container
            if can_seek and not active_trackers:
                next_f0 = min(jobs[sid]["f0"] for sid in pending_sids)
                if next_f0 > i + seek_gap:
                    target = max(i + 1, next_f0 - seek_lead)
                    cap.set(cv2.CAP_PROP_POS_FRAMES, target)
                    actual = int(round(cap.get(cv2.CAP_PROP_POS_FRAMES)))
                    if i < actual <= next_f0:
                        i = actual - 1
                    else:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, i + 1)
                        can_seek = False
            if not cap.grab():
                break
            i += 1
            for sid in list(pending_sids):
                if i > jobs[sid]["f1"]:
                    _finish_swing(sid)
            need = [
                sid for sid in detailed
                if sid not in finished and jobs[sid]["f0"] <= i <= jobs[sid]["f1"] and (i - jobs[sid]["f0"]) % fine == 0
            ]
            if not need:
                continue
            ok, frame = cap.retrieve()
            if not ok:
                continue
            frame = apply_roi(frame, args.roi)
            ts_ms = int(round(i * 1000.0 / fps))
            for sid in need:
                x1, y1, x2, y2 = jobs[sid]["box"]
                crop = frame[y1:y2, x1:x2]
                crop, _ = fit(crop, args.crop_size)
                det = None
                if backend and backend.kind:
                    tr = active_trackers.get(sid)
                    if tr is None:
                        if free_trackers:
                            tr = free_trackers.pop()
                        else:
                            tr = PoseBackend(running_mode="video", delegate=delegate, num_poses=2)
                            if not tr.kind:
                                tr = backend
                        active_trackers[sid] = tr
                    cands = tr.detect_all(crop, timestamp_ms=ts_ms)
                    det = lock_trackers[sid].select(cands, crop.shape[1], crop.shape[0])
                jobs[sid]["frames"].append({"f": i, "img": crop.copy(), "pose": det})
        for sid in detailed:
            if sid not in finished:
                _finish_swing(sid)
    finally:
        cap.release()
        for tr in list(active_trackers.values()) + list(free_trackers):
            if tr is not backend:
                tr.close()
    return jobs


def draw_skeleton(img, pts, hand, thick=None):
    h = img.shape[0]
    t = thick or max(2, h // 220)
    dom = {"right": {12, 14, 16}, "left": {11, 13, 15}}[hand]
    for a, b in BONES:
        if pts[a, 2] < 0.3 or pts[b, 2] < 0.3:
            continue
        col = (60, 200, 255) if (a in dom and b in dom) else (255, 220, 90)
        cv2.line(img, tuple(map(int, pts[a, :2])), tuple(map(int, pts[b, :2])), col, t, cv2.LINE_AA)
    for k in set(sum(BONES, ())) | {0}:
        if pts[k, 2] >= 0.3:
            cv2.circle(img, tuple(map(int, pts[k, :2])), t + 1, (255, 255, 255), -1, cv2.LINE_AA)
            cv2.circle(img, tuple(map(int, pts[k, :2])), t + 1, (40, 40, 40), 1, cv2.LINE_AA)
    return img


def label(img, text, org=(8, 22), scale=0.55, color=(255, 255, 255)):
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
    x, y = org
    cv2.rectangle(img, (x - 4, y - th - 5), (x + tw + 4, y + base + 1), (20, 20, 20), -1)
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)


POWER_CHAIN_NOTE = (
    "由单机位姿态估算的膝伸展、髋/肩旋转、肘部角速度与持拍手速度峰值时间，"
    "用于观察发力先后；不是肌肉用力、地面反作用力或动力链效率的测量。"
)
POWER_CHAIN_WINDOW = (-0.55, 0.20)
POWER_CHAIN_SPEC = (
    ("knee", "下肢蹬伸", "膝", "°/s"),
    ("hip", "髋部旋转", "髋", "°/s"),
    ("shoulder", "肩部旋转", "肩", "°/s"),
    ("elbow", "持拍侧肘部伸展", "肘", "°/s"),
    ("hand", "持拍手加速", "手", "躯干长/秒"),
)


def _unwrap_degrees(values):
    values = np.asarray(values, float)
    if not len(values):
        return values
    out = np.empty(len(values), float)
    out[0] = values[0]
    for k in range(1, len(values)):
        delta = (values[k] - out[k - 1] + 180.0) % 360.0 - 180.0
        out[k] = out[k - 1] + delta
    return out


def compute_power_chain(fs, t, Wd, P, sp, hand, pose_quality=1.0):
    """Estimate peak timing of proximal-to-distal segments around contact.

    The output is a single-camera pose proxy. It describes when each estimated
    angular/linear speed peaks, not how much force a muscle produced.
    """
    def unavailable(reason):
        return {
            "available": False,
            "reason": reason,
            "window_s": list(POWER_CHAIN_WINDOW),
            "segments": [],
            "order": [],
            "order_label": "",
            "matched": 0,
            "pair_total": 4,
            "sequence_score": None,
            "arm_early": False,
            "pattern": "unavailable",
            "status": "unknown",
            "headline": "暂无动力链时序",
            "note": POWER_CHAIN_NOTE,
            "confidence": "low",
        }

    if len(t) < 8 or len(fs) != len(t) or len(Wd) != len(t) or len(sp) != len(t):
        return unavailable("触球前后的有效姿态样本不足，未计算动力链时序。")
    window = (t >= POWER_CHAIN_WINDOW[0]) & (t <= POWER_CHAIN_WINDOW[1])
    indices = np.where(window)[0]
    span = float(t[indices[-1]] - t[indices[0]]) if len(indices) >= 2 else 0.0
    if len(indices) < 8 or span < 0.28:
        return unavailable("触球前后有效时间窗不足（需要至少 8 个样本且跨度 ≥ 0.28 秒）。")

    D = {
        "right": dict(sh=12, el=14, wr=16, hip=24, kn=26, an=28, ohip=23, okn=25, oan=27),
        "left": dict(sh=11, el=13, wr=15, hip=23, kn=25, an=27, ohip=24, okn=26, oan=28),
    }.get(hand, dict(sh=12, el=14, wr=16, hip=24, kn=26, an=28, ohip=23, okn=25, oan=27))

    hip_vec = Wd[:, 24] - Wd[:, 23]
    sh_vec = Wd[:, 12] - Wd[:, 11]
    hip_az = smooth_time(t, _unwrap_degrees(np.degrees(np.arctan2(hip_vec[:, 2], hip_vec[:, 0]))), 0.070)
    sh_az = smooth_time(t, _unwrap_degrees(np.degrees(np.arctan2(sh_vec[:, 2], sh_vec[:, 0]))), 0.070)
    dom_knee = smooth_time(t, np.array([
        angle3(Wd[k, D["hip"]], Wd[k, D["kn"]], Wd[k, D["an"]])
        for k in range(len(t))
    ], float), 0.070)
    off_knee = smooth_time(t, np.array([
        angle3(Wd[k, D["ohip"]], Wd[k, D["okn"]], Wd[k, D["oan"]])
        for k in range(len(t))
    ], float), 0.070)
    elbow_angles = smooth_time(t, np.array([
        angle3(Wd[k, D["sh"]], Wd[k, D["el"]], Wd[k, D["wr"]])
        for k in range(len(t))
    ], float), 0.070)

    def derivative(values, positive=False):
        out = np.zeros(len(t), float)
        for k in range(1, len(t)):
            dt = float(t[k] - t[k - 1])
            if dt <= 1e-3 or dt > 0.20:
                continue
            delta = (values[k] - values[k - 1]) / dt
            if not math.isfinite(float(delta)):
                continue
            out[k] = max(0.0, delta) if positive else abs(delta)
        return smooth_time(t, out, 0.065)

    speeds = {
        "knee": np.maximum(derivative(dom_knee, positive=True), derivative(off_knee, positive=True)),
        "hip": derivative(hip_az),
        "shoulder": derivative(sh_az),
        "elbow": derivative(elbow_angles, positive=True),
        "hand": smooth_time(t, np.maximum(sp, 0.0), 0.065),
    }
    segments = []
    peak_times = {}
    for key, name, short, unit in POWER_CHAIN_SPEC:
        local = speeds[key][indices]
        if not len(local) or not np.all(np.isfinite(local)):
            return unavailable("动力链速度序列包含无效值，未计算时序。")
        peak_idx = int(indices[int(np.argmax(local))])
        peak_value = float(speeds[key][peak_idx])
        minimum = 0.02 if key == "hand" else 0.5
        if peak_value <= minimum:
            peak_time = None
            relative_ms = None
        else:
            peak_time = round(float(t[peak_idx]), 3)
            relative_ms = int(round(float(t[peak_idx]) * 1000.0))
            peak_times[key] = peak_time
        segments.append({
            "key": key,
            "label": name,
            "short": short,
            "unit": unit,
            "peak": round(peak_value, 2),
            "peak_time_s": peak_time,
            "relative_ms": relative_ms,
        })

    usable = [item for item in segments if item["peak_time_s"] is not None]
    if len(usable) < 4:
        return unavailable("可辨识的关节/手部速度峰值不足，未判断动力链顺序。")
    order = [item["key"] for item in sorted(usable, key=lambda item: item["peak_time_s"])]
    labels = {item["key"]: item["short"] for item in usable}
    order_label = " → ".join(labels[key] for key in order)

    pair_specs = (
        ("knee", "hip", 0.060),
        ("hip", "shoulder", 0.045),
        ("shoulder", "elbow", 0.045),
        ("elbow", "hand", 0.045),
    )
    violated = []
    matched = 0
    for earlier, later, tolerance in pair_specs:
        if earlier not in peak_times or later not in peak_times:
            violated.append(f"{earlier}_to_{later}")
            continue
        if peak_times[earlier] <= peak_times[later] + tolerance:
            matched += 1
        else:
            violated.append(f"{earlier}_to_{later}")

    arm_early = False
    if "hip" in peak_times:
        if "shoulder" in peak_times and peak_times["shoulder"] < peak_times["hip"] - 0.060:
            arm_early = True
        if "elbow" in peak_times and peak_times["elbow"] < peak_times["hip"] - 0.045:
            arm_early = True
        if "hand" in peak_times and peak_times["hand"] < peak_times["hip"] - 0.020:
            arm_early = True

    if matched == 4 and not arm_early:
        pattern = "sequential"
        status = "good"
        headline = "发力峰值顺序接近下肢 → 髋 → 肩 → 肘 → 手。"
    elif arm_early:
        pattern = "arm_early"
        status = "watch"
        headline = "肩、肘或手部峰值早于髋部，可能更依赖上肢主动发力。"
    elif matched == 3:
        pattern = "mostly_sequential"
        status = "good"
        headline = "多数环节呈下肢 → 髋 → 肩 → 肘 → 手 的顺序，个别环节时间接近。"
    else:
        pattern = "mixed"
        status = "info"
        headline = "各环节峰值交错，本次样本尚未呈现清晰的自下而上顺序。"

    angular_peaks = [item["peak"] for item in usable if item["key"] != "hand"]
    hand_peaks = [item["peak"] for item in usable if item["key"] == "hand"]
    max_angular = max(angular_peaks, default=0.0)
    max_hand = max(hand_peaks, default=0.0)
    noisy = max_angular > 1800.0 or max_hand > 25.0
    if pose_quality >= 0.85 and len(indices) >= 24 and span >= 0.50 and not noisy:
        confidence = "high"
    elif pose_quality >= 0.70 and len(indices) >= 12 and not noisy:
        confidence = "medium"
    else:
        confidence = "low"

    evidence_parts = []
    for item in sorted(usable, key=lambda row: row["peak_time_s"]):
        evidence_parts.append(
            f"{item['label']} {item['relative_ms']:+d} ms（峰值 {item['peak']} {item['unit']}）"
        )
    return {
        "available": True,
        "reason": "",
        "window_s": list(POWER_CHAIN_WINDOW),
        "sample_count": int(len(indices)),
        "span_s": round(span, 2),
        "segments": segments,
        "order": order,
        "order_label": order_label,
        "matched": matched,
        "pair_total": len(pair_specs),
        "sequence_score": int(round(100.0 * matched / len(pair_specs))),
        "violations": violated,
        "arm_early": arm_early,
        "pattern": pattern,
        "status": status,
        "headline": headline,
        "evidence": "；".join(evidence_parts) + "（时间相对估计触球时刻，负值为触球前）。",
        "note": POWER_CHAIN_NOTE + (" 本次峰值偏大，可能受姿态抖动影响，建议结合原片复核。" if noisy else ""),
        "confidence": confidence,
    }


def swing_metrics(frames, fps, hand, contact_f=None):
    """Compute phases + metrics for one swing from its detailed frames. Returns dict or None."""
    D = {"right": dict(sh=12, el=14, wr=16, hip=24, kn=26, an=28, osh=11, oel=13, owr=15, ohip=23, okn=25, oan=27),
         "left": dict(sh=11, el=13, wr=15, hip=23, kn=25, an=27, osh=12, oel=14, owr=16, ohip=24, okn=26, oan=28)}[hand]
    idx = [k for k, fr in enumerate(frames) if fr["pose"] is not None]
    if len(idx) < 6:
        return None
    fs = np.array([frames[k]["f"] for k in idx])
    P = np.stack([frames[k]["pose"][0] for k in idx])   # image px (crop)
    Wd = np.stack([frames[k]["pose"][1] for k in idx])  # world metres, hip-centred
    P, Wd = _stabilize_lr_sequence(P, Wd)
    tl = np.array([max(torso_len(p), 1.0) for p in P])
    # racket-hand speed per frame (torso lengths / s)
    sp = np.zeros(len(idx))
    for k in range(1, len(idx)):
        dtk = (fs[k] - fs[k - 1]) / fps
        sp[k] = np.linalg.norm(P[k, D["wr"], :2] - P[k - 1, D["wr"], :2]) / tl[k] / max(dtk, 1e-3)
    spo = np.zeros(len(idx))
    for k in range(1, len(idx)):
        dtk = (fs[k] - fs[k - 1]) / fps
        spo[k] = np.linalg.norm(P[k, D["owr"], :2] - P[k - 1, D["owr"], :2]) / tl[k] / max(dtk, 1e-3)
    joined = (np.linalg.norm(P[:, 15, :2] - P[:, 16, :2], axis=1) / tl < 0.45) | (P[:, D["wr"], 2] < 0.3)
    sp = smooth(np.minimum(np.where(joined, np.maximum(sp, spo), sp), 45), 3)
    sound_ok = False
    if contact_f is not None:  # contact suggested by an impact sound - accept only if the hand is really swinging then
        c = int(np.argmin(np.abs(fs - contact_f)))
        lo, hi = max(0, c - 2), min(len(sp), c + 3)
        sound_ok = float(sp[lo:hi].max()) >= 0.3 * float(sp.max()) or float(sp.max()) < 3.0
    if sound_ok:
        pass
    elif contact_f is not None:  # the sound was probably a bounce or the wall: use the fastest hand moment instead
        c = int(np.argmax(sp))
    else:  # otherwise: fastest hand moment near the scan peak
        mid = np.where(np.abs(fs - fs[len(fs) // 2]) <= 0.3 * fps)[0]
        c = int(mid[np.argmax(sp[mid])])
    t = (fs - fs[c]) / fps  # seconds relative to contact estimate

    def at(sec):
        return int(np.argmin(np.abs(t - sec)))

    # backswing end = slowest hand moment in the 0.15-0.7 s before contact
    pre = np.where((t >= -0.7) & (t <= -0.12))[0]
    if len(pre):
        quiet = pre[sp[pre] < max(0.3 * float(sp[c]), 1.5)]
        b = int(quiet[-1]) if len(quiet) else int(pre[np.argmin(sp[pre])])
    else:
        b = at(-0.35)
    post = np.where((t >= 0.12) & (t <= 0.6))[0]
    # finish = slowest moment after contact
    fin = int(post[np.argmin(sp[post])]) if len(post) else at(0.35)
    phases = {"ready": at(min(t[b] - 0.25, -0.6)), "backswing": b, "forward": at(t[c] - 0.07),
              "contact": c, "extension": at(0.08), "finish": fin}

    def elbow(k, side="dom"):
        s, e, w = (D["sh"], D["el"], D["wr"]) if side == "dom" else (D["osh"], D["oel"], D["owr"])
        return angle3(Wd[k, s], Wd[k, e], Wd[k, w])

    def knee(k, side):
        h_, kn, an = (D["hip"], D["kn"], D["an"]) if side == "dom" else (D["ohip"], D["okn"], D["oan"])
        return angle3(Wd[k, h_], Wd[k, kn], Wd[k, an])

    def azimuth(k, a, b_):
        v = Wd[k, a] - Wd[k, b_]
        return math.degrees(math.atan2(v[2], v[0]))

    def sep(k):  # shoulder line vs hip line, about the vertical axis
        d = azimuth(k, 12, 11) - azimuth(k, 24, 23)
        return abs((d + 180) % 360 - 180)

    prep = np.where((t >= -0.6) & (t <= 0))[0]
    p = P[c]
    msh, mhip = (p[11, :2] + p[12, :2]) / 2, (p[23, :2] + p[24, :2]) / 2
    shw = float(np.linalg.norm(Wd[c, 11] - Wd[c, 12])) or 0.35
    near = np.where(np.abs(t) <= 0.1)[0]
    after = np.where(t > 0)[0]
    # which side of the body the hand is on during the backswing (+ = hitting-arm side)
    ax = Wd[:, D["sh"]] - Wd[:, D["osh"]]
    ax /= np.maximum(np.linalg.norm(ax, axis=1, keepdims=True), 1e-6)
    side_proj = np.einsum("ij,ij->i", Wd[:, D["wr"]] - (Wd[:, 11] + Wd[:, 12]) / 2, ax) / shw
    bs = np.where((t >= -0.45) & (t <= -0.1))[0]
    side_val = float(np.mean(side_proj[bs])) if len(bs) else 0.0
    both_hands = bool(len(near)) and (
        float(np.median([np.linalg.norm(P[k, 15, :2] - P[k, 16, :2]) / tl[k] for k in near])) < 0.38
        and float(np.median([np.linalg.norm(Wd[k, 15] - Wd[k, 16]) for k in near])) < 0.32)
    contact_h = float((mhip[1] - p[D["wr"], 1]) / max(mhip[1] - msh[1], 1.0))  # 0 = hip, 1 = shoulder
    peak = float(np.max(sp[np.abs(t) <= 0.15]))
    side_average = 0.5 * (side_val + float(side_proj[c]))
    if peak < 5.0:
        guess, guess_confidence = "soft_touch", "high"          # ball pick-up, feed, block
        guess_reason = "持拍手峰值速度较低，更像轻触或非完整挥拍。"
    elif contact_h > 1.25:
        guess, guess_confidence = "serve_or_overhead", "high"   # hand well above shoulder
        guess_reason = "触球时持拍手明显高于肩部，优先按发球或高压判断。"
    elif both_hands:
        guess, guess_confidence = "backhand_two_handed", "medium"
        guess_reason = "触球附近双手距离较近，按双手反手候选处理。"
    elif side_average < 0.15 and float(side_proj[c]) < 0.40:
        guess, guess_confidence = "backhand", "medium"
        guess_reason = "引拍与触球时持拍手相对身体更靠内侧，按单手反手候选处理。"
    elif side_val > 0.20 and float(side_proj[c]) >= 0.40:
        guess, guess_confidence = "forehand", "medium"
        guess_reason = "引拍与触球时持拍手持续位于持拍侧，按正手候选处理。"
    else:
        guess, guess_confidence = "unknown", "low"
        guess_reason = "机位侧向、遮挡或手臂轨迹不够明确，自动分类置信度不足。"

    trophy_win = np.where((t >= -0.80) & (t <= -0.15))[0]
    trophy_vals = []
    for k in trophy_win:
        pk = P[k]
        if pk[D["owr"], 2] < 0.25:
            continue
        k_msh = (pk[11, :2] + pk[12, :2]) / 2.0
        k_mhip = (pk[23, :2] + pk[24, :2]) / 2.0
        trophy_vals.append(float((k_mhip[1] - pk[D["owr"], 1]) / max(k_mhip[1] - k_msh[1], 1.0)))
    trophy_prep_h = max(trophy_vals) if trophy_vals else None

    m = {
        "elbow_angle_contact": r1(elbow(c)),
        "elbow_angle_backswing": r1(elbow(b)),
        "off_arm_elbow_backswing": r1(elbow(b, "off")),
        "knee_min_hitting_side": r1(min(knee(k, "dom") for k in prep)),
        "knee_min_other_side": r1(min(knee(k, "off") for k in prep)),
        "knee_at_contact_avg": r1((knee(c, "dom") + knee(c, "off")) / 2),
        "hip_shoulder_separation_max": r1(max(sep(k) for k in prep)),
        "shoulder_rotation_range": r1(abs(((azimuth(fin, 12, 11) - azimuth(b, 12, 11)) + 180) % 360 - 180)),
        "contact_height": r1((mhip[1] - p[D["wr"], 1]) / max(mhip[1] - msh[1], 1.0), 2),
        "trophy_prep_height": r1(trophy_prep_h, 2),
        "contact_side_reach": r1(float(side_proj[c]), 2),
        "contact_body_distance": r1(float(math.hypot(
            float(Wd[c, D["wr"], 0] - (Wd[c, 11, 0] + Wd[c, 12, 0]) / 2),
            float(Wd[c, D["wr"], 2] - (Wd[c, 11, 2] + Wd[c, 12, 2]) / 2),
        )) / shw, 2),
        "stance_width": r1(float(np.linalg.norm(Wd[c, 27] - Wd[c, 28])) / shw, 2),
        "trunk_lean_deg": r1(math.degrees(math.atan2(abs(msh[0] - mhip[0]), max(mhip[1] - msh[1], 1.0)))),
        "head_movement": r1(float(np.linalg.norm(P[near[-1], 0, :2] - P[near[0], 0, :2]) / tl[c]) if len(near) > 1 else float("nan"), 2),
        "finish_height": r1(float(np.max((P[after, D["sh"], 1] - P[after, D["wr"], 1]) / tl[after])) if len(after) else float("nan"), 2),
        "peak_hand_speed": r1(float(np.max(sp[np.abs(t) <= 0.15]))),
        "backswing_to_contact_s": r1(float(t[c] - t[b]), 2),
        "two_hands_at_contact": bool(both_hands),
    }
    vis = float(np.mean(P[:, [11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28], 2]))
    power_chain = compute_power_chain(fs, t, Wd, P, sp, hand, vis)
    return {"idx": idx, "phases": phases, "metrics": m, "power_chain": power_chain,
            "guess": guess, "guess_confidence": guess_confidence,
            "guess_reason": guess_reason,
            "pose_quality": round(vis, 2), "sound_ok": sound_ok,
            "contact_frame": int(fs[c])}


def write_swing(out, sid, job, info, fps, hand, strip_h, stroke_hint="auto"):
    """Save cached frames + landmarks + filmstrip for one swing. Returns json-able dict."""
    d = os.path.join(out, "swings", "s%02d" % sid)
    os.makedirs(d, exist_ok=True)
    frames = job["frames"]
    lm_out = {}
    for fr in frames:
        if fr["pose"] is not None:
            lm_out[str(fr["f"])] = [[round(float(x), 1), round(float(y), 1), round(float(v), 2)]
                                    for x, y, v in fr["pose"][0]]
    h, w = frames[0]["img"].shape[:2]
    rec = {"id": sid, "dir": os.path.relpath(d, out), "frame_size": [w, h],
           "frames": [fr["f"] for fr in frames], "crop_box": list(map(int, job["box"])),
           "contact_from_sound": bool(job.get("sound"))}
    order = ["ready", "backswing", "forward", "contact", "extension", "finish"]
    if info:
        ph = {k: frames[info["idx"][v]]["f"] for k, v in info["phases"].items()}
        rec["contact_from_sound"] = bool(info["sound_ok"])
        guess = info["guess"]
        guess_source = "auto"
        guess_confidence = info.get("guess_confidence") or "unknown"
        if stroke_hint in {"forehand", "backhand", "serve"}:
            guess = stroke_hint
            guess_source = "user"
            guess_confidence = "user"
        rec.update({"phases": ph, "metrics": info["metrics"], "guess": guess,
                    "guess_source": guess_source, "guess_confidence": guess_confidence,
                    "auto_guess": info["guess"], "auto_guess_confidence": info.get("guess_confidence"),
                    "guess_reason": info.get("guess_reason"),
                    "pose_quality": info["pose_quality"], "contact_frame": info["contact_frame"],
                    "power_chain": info.get("power_chain")})
        picks = [(k, ph[k]) for k in order]
    else:
        n = len(frames)
        picks = [(order[j], frames[min(n - 1, int(n * q))]["f"]) for j, q in enumerate((0.0, 0.3, 0.48, 0.55, 0.65, 0.95))]
        rec.update({"phases": dict(picks), "metrics": None, "guess": "unknown",
                    "guess_source": "auto", "guess_confidence": "low", "pose_quality": 0,
                    "power_chain": None})
    with open(os.path.join(d, "landmarks.json"), "w", encoding="utf-8") as f:
        json.dump({"frame_size": [w, h], "landmark_names": LM, "frames": lm_out}, f)
    byf = {fr["f"]: fr for fr in frames}
    for fno in sorted({fno for _, fno in picks}):
        if fno in byf:
            image_files.write_image(os.path.join(d, "f%06d.jpg" % fno), byf[fno]["img"], [cv2.IMWRITE_JPEG_QUALITY, 88])
    tiles = []
    cf = rec["phases"]["contact"]
    for name, fno in picks:
        fr = byf[fno]
        im = fr["img"].copy()
        if fr["pose"] is not None:
            draw_skeleton(im, fr["pose"][0], hand)
        im = cv2.resize(im, (int(w * strip_h / h), strip_h), interpolation=cv2.INTER_AREA)
        label(im, "%s  %+.2fs" % (name, (fno - cf) / fps))
        tiles.append(im)
    strip = np.concatenate([np.concatenate(tiles[:3], axis=1), np.concatenate(tiles[3:], axis=1)], axis=0)
    label(strip, "swing #%d  t=%.1fs  guess=%s" % (sid, cf / fps, rec["guess"]), (8, 2 * strip_h - 10), 0.55, (120, 255, 255))
    image_files.write_image(os.path.join(out, "strip_s%02d.jpg" % sid), strip, [cv2.IMWRITE_JPEG_QUALITY, 82])
    rec["strip"] = "strip_s%02d.jpg" % sid
    rec["time_s"] = round(cf / fps, 2)
    return rec, byf[cf]["img"]


def overview(out, thumbs, cols=6, th=220):
    tiles = []
    for sid, t_s, guess, im in thumbs:
        h, w = im.shape[:2]
        im = cv2.resize(im, (int(w * th / h), th), interpolation=cv2.INTER_AREA)
        tw = int(th * 0.9)
        if im.shape[1] >= tw:
            x0 = (im.shape[1] - tw) // 2
            im = im[:, x0:x0 + tw]
        else:
            im = cv2.copyMakeBorder(im, 0, 0, 0, tw - im.shape[1], cv2.BORDER_CONSTANT)
        label(im, "#%d %.0fs" % (sid, t_s), (5, 18), 0.5)
        label(im, guess[:9], (5, th - 8), 0.45, (120, 255, 255))
        tiles.append(im)
    if not tiles:
        return
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    rows = [np.concatenate(tiles[i:i + cols], axis=1) for i in range(0, len(tiles), cols)]
    image_files.write_image(os.path.join(out, "overview.jpg"), np.concatenate(rows, axis=0), [cv2.IMWRITE_JPEG_QUALITY, 80])


def candidate_sheet(path, args, fps, times, out, cols=6, tw=320):
    """Motion-only helper: one thumbnail per candidate moment so the coach can pick the real swings by eye."""
    want = {int(round(t * fps)): t for t in times}
    cap, _, _ = open_video(path)
    tiles, i, last = [], -1, max(want) if want else -1
    while i < last:
        if not cap.grab():
            break
        i += 1
        if i in want:
            ok, frame = cap.retrieve()
            if ok:
                frame = apply_roi(frame, args.roi)
                h, w = frame.shape[:2]
                im = cv2.resize(frame, (tw, int(h * tw / w)), interpolation=cv2.INTER_AREA)
                label(im, "%.2fs" % want[i], (5, 18), 0.5, (120, 255, 255))
                tiles.append(im)
    cap.release()
    if not tiles:
        return None
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    rows = [np.concatenate(tiles[k:k + cols], axis=1) for k in range(0, len(tiles), cols)]
    fn = os.path.join(out, "candidates.jpg")
    image_files.write_image(fn, np.concatenate(rows, axis=0), [cv2.IMWRITE_JPEG_QUALITY, 80])
    return fn


def aggregate(swings_out):
    """Per stroke-guess mean and spread of every metric (spread = consistency signal)."""
    groups = {}
    for s in swings_out:
        if s.get("metrics"):
            groups.setdefault(s["guess"], []).append(s["metrics"])
    agg = {}
    for g, ms in groups.items():
        a = {"count": len(ms)}
        for k in ms[0]:
            vals = [m[k] for m in ms if isinstance(m[k], (int, float)) and not isinstance(m[k], bool)]
            if vals:
                a[k] = {"mean": round(float(np.mean(vals)), 2), "sd": round(float(np.std(vals)), 2),
                        "min": round(float(min(vals)), 2), "max": round(float(max(vals)), 2)}
        agg[g] = a
    return agg


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("--out", required=True)
    ap.add_argument("--hand", default="auto", choices=["auto", "right", "left"], help="racket hand")
    ap.add_argument("--stroke-hint", default="auto", choices=["auto", "forehand", "backhand", "serve", "random"],
                    help="user-selected training stroke label")
    ap.add_argument("--max-swings", type=int, default=24, help="swings analysed in detail")
    ap.add_argument("--scan-fps", type=float, default=15.0)
    ap.add_argument("--crop-size", type=int, default=640, help="long side of cached player crops")
    ap.add_argument("--strip-height", type=int, default=400)
    ap.add_argument("--pre", type=float, default=0.8, help="seconds kept before contact")
    ap.add_argument("--post", type=float, default=0.6, help="seconds kept after contact")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=0.0)
    ap.add_argument("--at", default="", help="comma-separated contact times in seconds: analyse exactly these swings")
    ap.add_argument("--no-pose", action="store_true", help="skip the pose model (motion-only mode)")
    ap.add_argument("--delegate", default="auto", choices=["auto", "cpu", "gpu"], help="MediaPipe inference delegate")
    ap.add_argument("--roi", default="", help="x1,y1,x2,y2 (0-1) region containing the player to rate")
    ap.add_argument("--live-dir", default="", help="write live preview and progress JSON into this directory")
    args = ap.parse_args()
    args.roi = [float(v) for v in args.roi.split(",")] if args.roi else None
    os.makedirs(args.out, exist_ok=True)

    # Kick off FFmpeg audio onset extraction in parallel while pose model loads and scans
    audio_box = {"onsets": []}

    def _extract_audio():
        audio_box["onsets"] = audio_onsets(args.video)

    audio_thread = threading.Thread(target=_extract_audio, name="audio-onsets", daemon=True)
    audio_thread.start()

    # Load a single VIDEO-mode PoseBackend directly (no throwaway IMAGE warmup instance)
    if args.no_pose:
        backend = PoseBackend.__new__(PoseBackend)
        backend.kind, backend._impl, backend.delegate, backend.running_mode = None, None, "cpu", "video"
        backend.num_poses, backend._last_ts_ms, backend.error = 1, -1, "disabled with --no-pose"
    else:
        sys.stderr.flush()
        saved, devnull = os.dup(2), os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 2)
        try:
            backend = PoseBackend(running_mode="video", delegate=args.delegate, num_poses=3)
        finally:
            os.dup2(saved, 2)
            os.close(saved)
            os.close(devnull)
    mode = "pose" if backend.kind else "motion-only"
    if backend.kind:
        print("      pose delegate: %s (VIDEO tracking + multi-person lock enabled)" % getattr(backend, "delegate", "cpu"), flush=True)
    if not backend.kind:
        print("NOTE: pose model unavailable (%s). Running motion-only fallback." % backend.error)
    t0 = time.time()
    print("[1/3] scanning video for swings (%s mode)..." % mode, flush=True)
    cache = os.path.join(args.out, "scan_cache.npz")
    key = "%s|%d|%s|%s|%s|%s" % (os.path.abspath(args.video), os.path.getsize(args.video), args.scan_fps, args.roi, args.start, args.end)
    recs = None
    if os.path.exists(cache) and backend.kind:
        z = np.load(cache, allow_pickle=False)
        if str(z["key"]) == key:
            fps, stride, size = float(z["fps"]), int(z["stride"]), tuple(int(v) for v in z["size"])
            recs = [{"f": int(f), "pose": (p if ok else None), "motion": 0.0} for f, p, ok in zip(z["f"], z["pose"], z["ok"])]
            print("      (reusing cached scan)")
    live_dir = args.live_dir or None
    if recs is None:
        fps, stride, recs, size = scan(args.video, backend, args, live_dir)
        if recs and backend.kind:
            np.savez_compressed(cache, key=key, fps=fps, stride=stride, size=np.array(size), f=np.array([r["f"] for r in recs]),
                                ok=np.array([r["pose"] is not None for r in recs]),
                                pose=np.stack([r["pose"] if r["pose"] is not None else np.zeros((33, 3), np.float32) for r in recs]))
    # Release scan backend before detail_pass creates its pooled trackers (keeps backend.kind intact)
    backend.close()
    if not recs:
        sys.exit("ERROR: no frames decoded")
    audio_thread.join(timeout=310)
    onsets = audio_box["onsets"]
    print("      audio: %s" % ("%d sharp sounds found" % len(onsets) if onsets else "not available (contact timing from hand speed only)"))
    if args.at:
        hand = args.hand if args.hand != "auto" else "right"
        swings = [{"f": int(round(float(t) * fps)), "speed": 0.0, "sound": True} for t in args.at.split(",") if t.strip()]
        if backend.kind and args.hand == "auto":
            hand, _ = detect_swings(fps, stride, recs, "auto", onsets)
    else:
        hand, swings = detect_swings(fps, stride, recs, args.hand, onsets)
    if not backend.kind and not args.at:
        # Without a pose model the script cannot tell a swing from a bounce: show every candidate and let the coach choose.
        lo, hi = args.start, (args.end or 1e9)
        times = [t for t in onsets if lo <= t <= hi] or [s_["f"] / fps for s_ in swings]
        if len(times) > 64:
            times = [times[int(k)] for k in np.linspace(0, len(times) - 1, 64)]
        fn = candidate_sheet(args.video, args, fps, times, args.out)
        print("\nMOTION-ONLY MODE: no pose model, so swings cannot be picked automatically.")
        print("Look at %s (%d candidate moments: impacts and bounces)." % (fn, len(times)))
        print("Pick the frames where the racket meets the ball, then rerun with e.g.  --at \"%s\"" % ",".join("%.2f" % t for t in times[:3]))
        return
    detected = sum(r["pose"] is not None for r in recs) / len(recs) if backend.kind else None
    print("      %d swings found, racket hand=%s (confidence: %s)" % (len(swings), hand, getattr(detect_swings, "hand_confidence", "given")), flush=True)
    _write_live_json(live_dir, {"stage": "detect", "progress": 0.78, "swings_found": len(swings),
                                 "detection_rate": round(detected or 0, 2), "hand": hand})
    detailed = pick_detailed(swings, args.max_swings)
    print("[2/3] streaming detailed pose + filmstrips on %d swings..." % len(detailed), flush=True)
    _write_live_json(live_dir, {"stage": "detail", "progress": 0.80, "swings_found": len(swings),
                                 "detailed_planned": len(detailed), "detection_rate": round(detected or 0, 2), "hand": hand})
    import glob
    import shutil
    for old in glob.glob(os.path.join(args.out, "strip_s*.jpg")) + glob.glob(os.path.join(args.out, "peek_*.jpg")):
        os.remove(old)
    shutil.rmtree(os.path.join(args.out, "swings"), ignore_errors=True)
    swings_out, thumbs = [], []
    done_count = [0]

    def _on_swing_done(sid, job):
        if len(job["frames"]) < 6:
            return
        cf = swings[sid]["f"] if swings[sid].get("sound") else None
        info = swing_metrics(job["frames"], fps, hand, cf) if backend.kind else None
        rec, cimg = write_swing(args.out, sid, job, info, fps, hand, args.strip_height,
                                stroke_hint=args.stroke_hint)
        swings_out.append(rec)
        thumbs.append((sid, rec["time_s"], rec["guess"], cimg.copy()))
        done_count[0] += 1
        frac = done_count[0] / max(len(detailed), 1)
        _write_live_json(live_dir, {
            "stage": "detail", "progress": round(0.80 + 0.14 * frac, 3),
            "swings_found": len(swings), "detailed_planned": len(detailed),
            "detailed": done_count[0], "detection_rate": round(detected or 0, 2), "hand": hand,
        })

    detail_pass(args.video, backend, args, fps, swings, detailed, recs, stride, size, args.out,
                on_swing_done=_on_swing_done)
    swings_out.sort(key=lambda r: r["id"])
    thumbs.sort(key=lambda t_row: t_row[0])
    print("[3/3] writing overview + analysis.json...", flush=True)
    _write_live_json(live_dir, {"stage": "metrics", "progress": 0.95, "swings_found": len(swings),
                                 "detailed_planned": len(detailed), "detailed": len(swings_out),
                                 "detection_rate": round(detected or 0, 2), "hand": hand})
    overview(args.out, thumbs)
    dur = recs[-1]["f"] / fps
    times = [s["f"] / fps for s in swings]
    gaps = np.diff(times) if len(times) > 1 else np.array([])
    result = {
        "tool": "rate-my-tennis/analyze_video", "version": 1, "mode": mode,
        "video": {"file": os.path.basename(args.video), "fps": round(fps, 2), "duration_s": round(dur, 1),
                  "size": list(size)},
        "racket_hand": hand, "racket_hand_source": "user" if args.hand != "auto" else "auto-detected",
        "racket_hand_confidence": getattr(detect_swings, "hand_confidence", "given"),
        "pose_detection_rate": r1(detected, 2),
        "swings_detected": len(swings),
        "contact_timing": "impact sound" if onsets else "hand speed",
        "all_swing_times_s": [round(x, 1) for x in times],
        "median_gap_between_swings_s": r1(float(np.median(gaps)), 2) if len(gaps) else None,
        "swings": swings_out,
        "aggregate_by_guess": aggregate(swings_out),
        "notes": [
            "contact frame = the impact sound when audio is available (contact_from_sound), else peak racket-hand speed (+-2 frames).",
            "angles come from a monocular 3D pose estimate: trust elbow/knee to about +-10 deg, rotation to about +-20 deg.",
            "'guess' is a heuristic stroke label and is often wrong when the player stands side-on to the camera - label every swing by eye.",
            "left/right landmarks can swap when the player's back is to the camera; check the highlighted (orange) arm is the racket arm.",
        ],
    }
    with open(os.path.join(args.out, "analysis.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    backend.close()
    _write_live_json(live_dir, {"stage": "report", "progress": 0.98, "swings_found": len(swings),
                                 "detailed": len(swings_out), "detection_rate": round(detected or 0, 2), "hand": hand})
    print("done in %.0fs -> %s" % (time.time() - t0, os.path.join(args.out, "analysis.json")))
    print("swings detected: %d | detailed: %s" % (len(swings), [s["id"] for s in swings_out]))
    for g, a in result["aggregate_by_guess"].items():
        print("  %-18s x%d" % (g, a["count"]))
    print("next: look at overview.jpg, then strip_sNN.jpg for each swing.")


if __name__ == "__main__":
    main()
