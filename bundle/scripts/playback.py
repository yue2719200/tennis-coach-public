"""Create a local, seekable proxy without changing analysis assets."""
import subprocess
import uuid

import cv2
import imageio_ffmpeg


def duration(path):
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.read()[0]:
            raise ValueError("无法读取视频画面，请确认原片完整且所在磁盘已连接。")
        fps = cap.get(cv2.CAP_PROP_FPS)
        return cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps if fps else 0
    finally:
        cap.release()


def convert(source, progress):
    seconds = duration(source)
    target = source.parent / "playback.mp4"
    temp = target.with_name(f"playback-{uuid.uuid4().hex}.mp4")
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error",
           "-progress", "pipe:1", "-threads", "3", "-i", str(source),
           "-map", "0:V:0", "-map", "0:a:0?", "-map_metadata", "-1",
           "-vf", "scale=w='min(iw,1280)':h='min(ih,1280)':force_original_aspect_ratio=decrease:force_divisible_by=2",
           "-c:v", "libx264", "-threads", "3", "-preset", "veryfast", "-crf", "21",
           "-pix_fmt", "yuv420p", "-fps_mode", "vfr", "-c:a", "aac", "-ac", "2",
           "-b:a", "128k", "-movflags", "+faststart", str(temp)]
    try:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf8", errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            for line in proc.stdout:
                key, _, value = line.strip().partition("=")
                if seconds > 0 and key == "out_time_us" and value.isdigit():
                    progress(min(1.0, max(0.0, int(value) / 1e6 / seconds)))
            if proc.wait():
                raise ValueError("兼容转码失败，请检查磁盘余量、目录写入权限和原片完整性。")
        if duration(temp) <= 0:
            raise ValueError("回放副本校验失败，请重试。")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
