import sys
from pathlib import Path
import tkinter as tk
import imageio_ffmpeg
import cv2
import numpy as np
import app_version
from analyze_video import PoseBackend
import coaching
import coach_report
import court
import ball_scan
import playback
import pick_folder
import pick_video
import lan_upload
import image_files
import insights
import footwork
import cloud_queue
import cloud_coach
import cloud_worker
import gpt_coach
import studio
import uninstall_support

try:
    root = tk.Tk()
    root.withdraw()
    root.destroy()
except tk.TclError:
    # Headless environments without a display server still validate tkinter import above.
    pass

app_dir = Path(__file__).resolve().parent.parent
required = [
    Path(sys.executable).with_name("pythonw.exe"),
    app_dir / "VERSION",
    app_dir / "assets" / "pose_landmarker_full.task",
    app_dir / "ui" / "index.html",
    app_dir / "ui" / "app.js",
    app_dir / "ui" / "court.js",
    app_dir / "ui" / "styles.css",
    app_dir / "ui" / "js" / "state.js",
    app_dir / "ui" / "js" / "utils.js",
    app_dir / "ui" / "js" / "roi.js",
    app_dir / "ui" / "js" / "insights.js",
    app_dir / "ui" / "js" / "settings.js",
    app_dir / "ui" / "js" / "video-overlay.js",
    app_dir / "ui" / "js" / "cloud.js",
    app_dir / "ui" / "js" / "deep-coach.js",
    app_dir / "ui" / "js" / "batch.js",
    app_dir / "ui" / "js" / "compare.js",
    app_dir / "ui" / "js" / "lan.js",
    app_dir / "scripts" / "app_version.py",
    app_dir / "scripts" / "pick_video.py",
    app_dir / "scripts" / "lan_upload.py",
    app_dir / "scripts" / "uninstall_support.py",
    app_dir / "scripts" / "uninstall_dialog.py",
]
missing = [str(path) for path in required if not path.is_file() or path.stat().st_size == 0]
if missing:
    sys.exit("Missing runtime files: " + ", ".join(missing))

expected_version = app_version.APP_VERSION
if (
    studio.APP_VERSION != expected_version
    or coaching.VERSION != expected_version
    or not callable(coaching.build_coaching)
    or not callable(coach_report.generate_session)
    or not callable(court.measure)
    or not callable(ball_scan.scan)
    or not callable(playback.convert)
    or not callable(pick_folder.main)
    or not callable(pick_video.main)
    or not callable(lan_upload.render_qr_svg)
    or not callable(image_files.write_image)
    or not callable(insights.build)
    or not callable(footwork.analyze_session)
    or not callable(cloud_queue.create_job)
    or not callable(cloud_coach.generate)
    or not callable(cloud_worker.process_once)
    or not callable(gpt_coach.build_pack)
    or not callable(gpt_coach.import_review)
    or not callable(uninstall_support.schedule_uninstall)
):
    sys.exit("Studio modules failed validation")

model = PoseBackend(running_mode="VIDEO")
try:
    if model.kind != "tasks":
        sys.exit(str(model.error))
    model.detect(np.zeros((128, 128, 3), np.uint8), timestamp_ms=0)
finally:
    model.close()

print("OK", studio.APP_VERSION, imageio_ffmpeg.get_ffmpeg_version(), cv2.__version__, sys.version)
