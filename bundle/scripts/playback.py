"""Create a local, seekable proxy without changing analysis assets."""
import os
import subprocess
import tempfile
import uuid

import cv2
import imageio_ffmpeg

_HW_ENCODER_CACHE = None


def duration(path):
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.read()[0]:
            raise ValueError("无法读取视频画面，请确认原片完整且所在磁盘已连接。")
        fps = cap.get(cv2.CAP_PROP_FPS)
        return cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps if fps else 0
    finally:
        cap.release()


def probe_hw_encoder():
    """Probe Windows/GPU hardware H.264 encoder once per process; returns (codec, args) or None."""
    global _HW_ENCODER_CACHE
    if _HW_ENCODER_CACHE is not None:
        return _HW_ENCODER_CACHE or None
    if os.environ.get("TENNIS_COACH_DISABLE_HW_ENCODE") == "1":
        _HW_ENCODER_CACHE = False
        return None
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    candidates = []
    if os.name == "nt":
        candidates = [
            ("h264_mf", ["-rate_control", "quality", "-quality", "78"]),
            ("h264_nvenc", ["-preset", "p4", "-cq", "23"]),
            ("h264_qsv", ["-global_quality", "23"]),
            ("h264_amf", ["-quality", "balanced"]),
        ]
    with tempfile.TemporaryDirectory() as td:
        probe_out = os.path.join(td, "probe.mp4")
        for codec, extra in candidates:
            cmd = [
                ffmpeg_exe, "-nostdin", "-y", "-v", "error",
                "-f", "lavfi", "-i", "testsrc=duration=0.2:size=320x180:rate=30",
                "-c:v", codec, *extra, "-pix_fmt", "yuv420p", "-movflags", "+faststart", probe_out,
            ]
            try:
                res = subprocess.run(
                    cmd, capture_output=True, timeout=8,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if res.returncode == 0 and os.path.isfile(probe_out) and os.path.getsize(probe_out) > 500:
                    _HW_ENCODER_CACHE = (codec, extra)
                    return _HW_ENCODER_CACHE
            except Exception:
                continue
    _HW_ENCODER_CACHE = False
    return None


def _run_ffmpeg_convert(ffmpeg_exe, source, temp, seconds, progress, codec_args):
    cmd = [
        ffmpeg_exe, "-nostdin", "-v", "error",
        "-progress", "pipe:1", "-threads", "3", "-i", str(source),
        "-map", "0:V:0", "-map", "0:a:0?", "-map_metadata", "-1",
        "-vf", "scale=w='min(iw,1280)':h='min(ih,1280)':force_original_aspect_ratio=decrease:force_divisible_by=2",
        *codec_args,
        "-pix_fmt", "yuv420p", "-fps_mode", "vfr", "-c:a", "aac", "-ac", "2",
        "-b:a", "128k", "-movflags", "+faststart", str(temp),
    ]
    with subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:
        for line in proc.stdout:
            key, _, value = line.strip().partition("=")
            if seconds > 0 and key == "out_time_us" and value.isdigit():
                progress(min(1.0, max(0.0, int(value) / 1e6 / seconds)))
        return proc.wait()


def convert(source, progress):
    seconds = duration(source)
    target = source.parent / "playback.mp4"
    temp = target.with_name(f"playback-{uuid.uuid4().hex}.mp4")
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    attempts = []
    hw = probe_hw_encoder()
    if hw:
        codec, extra = hw
        attempts.append(["-c:v", codec, *extra])
    attempts.append(["-c:v", "libx264", "-threads", "3", "-preset", "veryfast", "-crf", "21"])
    try:
        ok = False
        for codec_args in attempts:
            temp.unlink(missing_ok=True)
            rc = _run_ffmpeg_convert(ffmpeg_exe, source, temp, seconds, progress, codec_args)
            if rc == 0 and temp.is_file():
                try:
                    if duration(temp) > 0:
                        ok = True
                        break
                except ValueError:
                    pass
        if not ok:
            raise ValueError("兼容转码失败，请检查磁盘余量、目录写入权限和原片完整性。")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
