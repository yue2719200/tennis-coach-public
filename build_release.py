"""Build the privacy-checked embedded payload for the Tennis Coach installer."""

from pathlib import Path
import re
import sys
import zipfile


ROOT = Path(__file__).resolve().parent
BUNDLE = ROOT / "bundle"
PAYLOAD = ROOT / "payload.zip"
OUTPUT = ROOT.parent / "outputs" / "TennisCoach-Setup-0.8.1-x64.exe"
VIDEO_SUFFIXES = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm"}
WINDOWS_USER_PATH = re.compile(rb"[a-z]:\\users\\[^\\\r\n]+", re.IGNORECASE)
REQUIRED = [
    "python.exe",
    "pythonw.exe",
    "scripts/check.py",
    "scripts/studio.py",
    "scripts/coaching.py",
    "scripts/coach_report.py",
    "scripts/uninstall_support.py",
    "scripts/uninstall_dialog.py",
    "ui/index.html",
    "ui/app.js",
    "ui/court.js",
    "scripts/playback.py",
    "scripts/ball_scan.py",
    "scripts/insights.py",
    "scripts/footwork.py",
    "scripts/cloud_queue.py",
    "scripts/cloud_coach.py",
    "scripts/cloud_worker.py",
    "scripts/gpt_coach.py",
    "requirements-cloud.txt",
    "ui/styles.css",
]


def included_files():
    for path in sorted(BUNDLE.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(BUNDLE)
        if "__pycache__" in relative.parts or "sample_data" in relative.parts:
            continue
        if path.suffix.lower() in {".pyc"} | VIDEO_SUFFIXES:
            continue
        yield path, relative


def main():
    for required in REQUIRED:
        path = BUNDLE / required
        if not path.is_file() or path.stat().st_size == 0:
            raise SystemExit(f"Missing required bundle file: {required}")

    entries = 0
    total_bytes = 0
    with zipfile.ZipFile(PAYLOAD, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=2) as archive:
        for path, relative in included_files():
            data = path.read_bytes()
            if WINDOWS_USER_PATH.search(data):
                raise SystemExit(f"Privacy check failed: {relative}")
            archive.writestr(relative.as_posix(), data)
            entries += 1
            total_bytes += len(data)
    print(f"payload entries={entries} bytes={PAYLOAD.stat().st_size} source_bytes={total_bytes}")


if __name__ == "__main__":
    sys.exit(main())
