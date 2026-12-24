"""Build the privacy-checked embedded payload for the Tennis Coach installer."""

from pathlib import Path
import os
import re
import sys
import zipfile


ROOT = Path(__file__).resolve().parent
BUNDLE = ROOT / "bundle"
PAYLOAD = ROOT / "payload.zip"
VIDEO_SUFFIXES = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm"}

# Generic privacy patterns (UTF-8/ASCII and UTF-16LE) plus common secret prefixes
PRIVACY_PATTERNS = [
    ("windows_user_path_utf8", re.compile(rb"[a-z]:\\users\\[^\\\r\n\x00\"']+", re.IGNORECASE)),
    ("macos_user_path_utf8", re.compile(rb"/Users/[^/\r\n\x00\"']+")),
    ("windows_user_path_utf16le", re.compile(rb"[a-z]\x00:\x00\\\x00u\x00s\x00e\x00r\x00s\x00\\\x00", re.IGNORECASE)),
    ("openai_key", re.compile(rb"sk-[A-Za-z0-9_-]{20,}")),
    ("google_api_key", re.compile(rb"AIza[0-9A-Za-z_-]{20,}")),
    ("github_pat", re.compile(rb"ghp_[A-Za-z0-9]{20,}")),
]

# Directories and files verified unused at runtime (non-destructive exclusion from payload.zip)
EXCLUDED_REL_PREFIXES = (
    "Lib/site-packages/cv2/data/",
    "Lib/site-packages/_sounddevice_data/",
    "Lib/site-packages/matplotlib/mpl-data/sample_data/",
    "Lib/site-packages/matplotlib/tests/",
    "Lib/pydoc_data/",
    "Lib/lib2to3/",
    "Lib/venv/",
    "Lib/idlelib/",
    "Lib/ensurepip/",
)
EXCLUDED_EXACT = {
    "Lib/site-packages/sounddevice.py",
    "Lib/site-packages/mediapipe/tasks/c/dxcompiler.dll",
    "scripts/build_report.py",
    "scripts/summarize.py",
    "scripts/peek.py",
}

REQUIRED = [
    "python.exe",
    "pythonw.exe",
    "VERSION",
    "assets/pose_landmarker_full.task",
    "requirements-cloud.txt",
    "scripts/app_version.py",
    "scripts/analyze_video.py",
    "scripts/check.py",
    "scripts/studio.py",
    "scripts/coaching.py",
    "scripts/coach_report.py",
    "scripts/court.py",
    "scripts/image_files.py",
    "scripts/pick_folder.py",
    "scripts/pick_video.py",
    "scripts/lan_upload.py",
    "scripts/playback.py",
    "scripts/ball_scan.py",
    "scripts/insights.py",
    "scripts/footwork.py",
    "scripts/cloud_queue.py",
    "scripts/cloud_coach.py",
    "scripts/cloud_worker.py",
    "scripts/gpt_coach.py",
    "scripts/uninstall_support.py",
    "scripts/uninstall_dialog.py",
    "ui/index.html",
    "ui/app.js",
    "ui/court.js",
    "ui/styles.css",
    "ui/js/state.js",
    "ui/js/utils.js",
    "ui/js/roi.js",
    "ui/js/insights.js",
    "ui/js/settings.js",
    "ui/js/video-overlay.js",
    "ui/js/cloud.js",
    "ui/js/deep-coach.js",
    "ui/js/batch.js",
    "ui/js/compare.js",
    "ui/js/lan.js",
]


def _should_exclude(relative: Path) -> bool:
    rel_posix = relative.as_posix()
    if "__pycache__" in relative.parts or "sample_data" in relative.parts:
        return True
    if relative.suffix.lower() in {".pyc", ".pyo"} | VIDEO_SUFFIXES:
        return True
    if rel_posix in EXCLUDED_EXACT:
        return True
    if any(rel_posix.startswith(prefix) for prefix in EXCLUDED_REL_PREFIXES):
        return True
    if rel_posix.startswith("DLLs/_test") and relative.suffix.lower() == ".pyd":
        return True
    if rel_posix.startswith("Lib/site-packages/fontTools/") and relative.suffix.lower() == ".c":
        return True
    if rel_posix.startswith("Lib/site-packages/PIL/_avif"):
        return True
    return False


def included_files():
    for path in sorted(BUNDLE.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(BUNDLE)
        if _should_exclude(relative):
            continue
        yield path, relative


def _privacy_findings(data: bytes, relative: Path, current_user_bytes: bytes | None, current_user_utf16: bytes | None):
    rel_posix = relative.as_posix()
    # Only scan project source/config/ui/scripts for generic user paths & secrets;
    # third-party vendored binaries/wheel metadata are also scanned for local builder username (UTF-8 & UTF-16LE).
    is_project_file = (
        rel_posix.startswith(("scripts/", "ui/", "references/"))
        or rel_posix in {"VERSION", "requirements-cloud.txt"}
    )
    lowered = data.lower()
    if current_user_bytes and current_user_bytes in lowered:
        return f"local username match (utf-8) in {rel_posix}"
    if current_user_utf16 and current_user_utf16 in lowered:
        return f"local username match (utf-16le) in {rel_posix}"
    if is_project_file:
        for label, pattern in PRIVACY_PATTERNS:
            if pattern.search(data):
                return f"{label} in {rel_posix}"
    return None


def main():
    for required in REQUIRED:
        path = BUNDLE / required
        if not path.is_file() or path.stat().st_size == 0:
            raise SystemExit(f"Missing required bundle file: {required}")

    version = (BUNDLE / "VERSION").read_text(encoding="utf-8").strip()
    user_name = (os.environ.get("USERNAME") or os.environ.get("USER") or "").strip().lower()
    valid_user = len(user_name) >= 4 and user_name not in {"user", "admin", "runner", "root"}
    current_user_bytes = user_name.encode("utf-8") if valid_user else None
    current_user_utf16 = user_name.encode("utf-16le") if valid_user else None

    entries = 0
    total_bytes = 0
    excluded = 0
    with zipfile.ZipFile(PAYLOAD, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(BUNDLE.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(BUNDLE)
            if _should_exclude(relative):
                excluded += 1
                continue
            data = path.read_bytes()
            finding = _privacy_findings(data, relative, current_user_bytes, current_user_utf16)
            if finding:
                raise SystemExit(f"Privacy check failed: {finding}")
            archive.writestr(relative.as_posix(), data)
            entries += 1
            total_bytes += len(data)
    print(
        f"version={version} payload entries={entries} excluded={excluded} "
        f"bytes={PAYLOAD.stat().st_size} source_bytes={total_bytes}"
    )


if __name__ == "__main__":
    sys.exit(main())
