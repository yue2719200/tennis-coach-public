import sys
from pathlib import Path
import tkinter as tk
import imageio_ffmpeg
import cv2
import numpy as np
from analyze_video import PoseBackend
import coaching
import coach_report
import insights
import footwork
import cloud_queue
import cloud_coach
import cloud_worker
import gpt_coach
import studio
import uninstall_support

root = tk.Tk()
root.withdraw()
root.destroy()
app_dir = Path(__file__).resolve().parent.parent
required = [
    Path(sys.executable).with_name("pythonw.exe"),
    app_dir / "ui" / "court.js",
    app_dir / "ui" / "index.html",
    app_dir / "ui" / "app.js",
    app_dir / "ui" / "styles.css",
    app_dir / "scripts" / "uninstall_support.py",
    app_dir / "scripts" / "uninstall_dialog.py",
]
missing = [str(path) for path in required if not path.is_file() or path.stat().st_size == 0]
if missing:
    sys.exit("Missing runtime files: " + ", ".join(missing))
if (
    studio.APP_VERSION != "0.8.1"
    or not callable(coaching.build_coaching)
    or not callable(coach_report.generate_session)
    or not callable(insights.build)
    or not callable(footwork.analyze_tracking)
    or not callable(cloud_queue.create_job)
    or not callable(cloud_coach.generate)
    or not callable(cloud_worker.process_once)
    or not callable(gpt_coach.build_pack)
    or not callable(gpt_coach.import_review)
    or not callable(uninstall_support.schedule_uninstall)
):
    sys.exit("Studio modules failed validation")
model = PoseBackend()
if model.kind != 'tasks':
    sys.exit(str(model.error))
model.detect(np.zeros((128, 128, 3), np.uint8))
print('OK', studio.APP_VERSION, imageio_ffmpeg.get_ffmpeg_version(), cv2.__version__, sys.version)
