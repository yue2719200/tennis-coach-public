"""Queue worker for a Colab GPU runtime or a persistent GPU server."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile

import cloud_coach
import cloud_queue
import coach_report
import footwork


HERE = Path(__file__).resolve().parent
BUNDLE_DIR = HERE.parent
SKIP_RESULT_FILES = {"analysis.log", "live.jpg", "live.json", "status.json", "job.json", "scan_cache.npz"}


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, path)


def _status(workdir, stage, progress, **extra):
    payload = {
        "stage": stage,
        "progress": round(max(0.0, min(1.0, progress)), 3),
        "updated_at": _now(),
        **extra,
    }
    try:
        _write_json(Path(workdir) / "status.json", payload)
    except OSError:
        pass
    return payload


def _move_dir(source, target):
    source, target = Path(source), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, target)
    except OSError:
        shutil.move(str(source), str(target))


def recover_stale(cloud_root, stale_seconds=1800):
    cloud_root = Path(cloud_root)
    recovered = []
    working_root = cloud_root / "working"
    if not working_root.is_dir():
        return recovered
    now = time.time()
    for folder in sorted(working_root.iterdir()):
        if not folder.is_dir() or folder.name.startswith(".") or not (folder / "job.json").is_file():
            continue
        marker = folder / "status.json"
        try:
            age = now - (marker if marker.is_file() else folder / "job.json").stat().st_mtime
        except OSError:
            continue
        if age < stale_seconds:
            continue
        inbox = cloud_root / "inbox" / folder.name
        if inbox.exists():
            continue
        try:
            _move_dir(folder, inbox)
            recovered.append(folder.name)
        except OSError:
            continue
    return recovered


def _video_sync_ready(folder, job):
    """Return True if the queued job video is completely synced (or has no integrity metadata)."""
    video_name = job.get("video_file")
    if not isinstance(video_name, str) or Path(video_name).name != video_name:
        # Let process_job reject traversal/malformed metadata cleanly into failed/.
        return True
    expected_size = job.get("video_size")
    expected_sha = job.get("video_sha256")
    if not expected_size and not expected_sha:
        return True
    video_path = folder / video_name
    if not video_path.is_file():
        return False
    try:
        if expected_size and video_path.stat().st_size != int(expected_size):
            return False
        if expected_sha and cloud_queue._sha256(video_path) != str(expected_sha):
            return False
    except OSError:
        return False
    return True


def claim_next(cloud_root):
    cloud_root = cloud_queue.ensure_layout(cloud_root)
    for folder in sorted((cloud_root / "inbox").iterdir()):
        if not folder.is_dir() or folder.name.startswith(".") or not (folder / "job.json").is_file():
            continue
        job = _read_json(folder / "job.json")
        if isinstance(job, dict) and not _video_sync_ready(folder, job):
            continue
        working = cloud_root / "working" / folder.name
        if working.exists():
            continue
        try:
            _move_dir(folder, working)
            return working
        except OSError:
            continue
    return None


def _run_pose(job, workdir, video_path, status_dir=None):
    options = job.get("options") or {}
    command = [
        sys.executable, "-B", "-X", "utf8", str(HERE / "analyze_video.py"),
        str(video_path), "--out", str(workdir), "--live-dir", str(workdir),
        "--hand", options.get("hand") or "auto",
        "--max-swings", str(options.get("max_swings") or 24),
        "--delegate", "auto",
    ]
    stroke_hint = options.get("stroke_hint") or job.get("stroke_hint")
    if stroke_hint in {"forehand", "backhand", "serve", "random"}:
        command += ["--stroke-hint", stroke_hint]
    if isinstance(options.get("roi"), list) and len(options["roi"]) == 4:
        command += ["--roi", ",".join(f"{float(value):.6f}" for value in options["roi"])]
    if float(options.get("start") or 0) > 0:
        command += ["--start", str(options["start"])]
    if float(options.get("end") or 0) > 0:
        command += ["--end", str(options["end"])]
    log_path = Path(workdir) / "analysis.log"
    stop_heartbeat = threading.Event()
    job_id = job.get("job_id") or Path(workdir).name

    def _heartbeat():
        while not stop_heartbeat.wait(20.0):
            if status_dir is None:
                continue
            live = _read_json(Path(workdir) / "live.json", {}) or {}
            prog = float(live.get("progress") or 0.08)
            _status(status_dir, "pose", max(0.08, min(0.75, prog)), job_id=job_id)

    hb_thread = threading.Thread(target=_heartbeat, daemon=True) if status_dir is not None else None
    if hb_thread:
        hb_thread.start()
    try:
        with open(log_path, "w", encoding="utf-8") as log:
            completed = subprocess.run(
                command, cwd=str(BUNDLE_DIR), stdout=log, stderr=subprocess.STDOUT,
                env=dict(os.environ, PYTHONIOENCODING="utf-8"), timeout=3600, check=False,
            )
    finally:
        stop_heartbeat.set()
        if hb_thread:
            hb_thread.join(timeout=2.0)
    if completed.returncode != 0:
        tail = ""
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-1400:]
        except OSError:
            pass
        raise RuntimeError(f"云端姿态分析失败（退出码 {completed.returncode}）：{tail.strip()}")


def _session_meta(job, video_path):
    options = job.get("options") or {}
    return {
        "training_date": options.get("training_date") or job.get("training_date") or datetime.now().date().isoformat(),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "video_name": job.get("video_name") or Path(video_path).name,
        "source_file": Path(video_path).name,
        "stroke_hint": options.get("stroke_hint") or "auto",
        "scene": options.get("scene") or job.get("scene") or "unspecified",
        "hand": options.get("hand") or "auto",
        "roi": options.get("roi"),
        "start": float(options.get("start") or 0),
        "end": float(options.get("end") or 0),
        "max_swings": int(options.get("max_swings") or 24),
        "cloud_processed": True,
        "cloud_processed_at": _now(),
    }


def _result_files(workdir):
    workdir = Path(workdir)
    for path in sorted(workdir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(workdir)
        if relative.name in SKIP_RESULT_FILES:
            continue
        if relative.parts and relative.parts[0].startswith("source."):
            continue
        if path.name.startswith("playback-") or path.suffix.lower() in cloud_queue.VIDEO_SUFFIXES:
            continue
        yield path, relative


def _write_result(cloud_root, job_id, workdir, result):
    outbox = Path(cloud_root) / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    staging = outbox / f".tmp-{job_id}-{uuid.uuid4().hex}"
    staging.mkdir(parents=True)
    try:
        archive = staging / "result.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as bundle:
            for path, relative in _result_files(workdir):
                ctype = zipfile.ZIP_STORED if path.suffix.lower() in (".jpg", ".jpeg", ".png") else zipfile.ZIP_DEFLATED
                bundle.write(path, relative.as_posix(), compress_type=ctype)
        result_out = dict(result)
        result_out["zip_size"] = archive.stat().st_size
        result_out["zip_sha256"] = cloud_queue._sha256(archive)
        _write_json(staging / "result.json", result_out)
        if (outbox / job_id).exists():
            shutil.rmtree(outbox / job_id, ignore_errors=True)
        _move_dir(staging, outbox / job_id)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def process_job(workdir, cloud_root, runner=None, ai_base="", ai_key="", ai_model="", keep_workdir=False):
    queue_workdir = Path(workdir)
    job = _read_json(queue_workdir / "job.json")
    if not isinstance(job, dict):
        raise ValueError("任务缺少有效的 job.json。")
    job_id = job.get("job_id") or queue_workdir.name
    video_name = job.get("video_file")
    if not isinstance(video_name, str) or Path(video_name).name != video_name:
        raise ValueError("云端任务的视频文件名无效。")
    if Path(video_name).suffix.lower() not in cloud_queue.VIDEO_SUFFIXES:
        raise ValueError("云端任务的视频格式不受支持。")
    source_video = (queue_workdir / video_name).resolve()
    if source_video.parent != queue_workdir.resolve() or not source_video.is_file():
        raise ValueError("云端任务缺少视频文件。")
    # Run analysis in a fast local temp directory named after job_id so session.json id matches cleanly.
    local_root = Path(tempfile.mkdtemp(prefix="tc-work-"))
    local_dir = local_root / job_id
    local_dir.mkdir(parents=True, exist_ok=True)
    try:
        local_video = local_dir / video_name
        shutil.copy2(source_video, local_video)
        _status(queue_workdir, "pose", 0.08, job_id=job_id)
        if runner is None:
            _run_pose(job, local_dir, local_video, status_dir=queue_workdir)
        else:
            runner(job, local_dir, local_video)
        if not (local_dir / "analysis.json").is_file():
            raise RuntimeError("姿态分析未生成 analysis.json。")
        _status(queue_workdir, "report", 0.76, job_id=job_id)
        meta = _session_meta(job, local_video)
        _write_json(local_dir / "session_meta.json", meta)
        coach_report.generate_session(local_dir, meta)

        _status(queue_workdir, "footwork", 0.84, job_id=job_id)
        corners = job.get("court_corners")
        if isinstance(corners, list) and len(corners) == 4:
            tracking = _read_json(local_dir / "tracking.json", {}) or {}
            analysis = _read_json(local_dir / "analysis.json", {}) or {}
            try:
                foot = footwork.analyze_tracking(tracking, corners, analysis.get("swings") or [])
                foot["court_corners"] = corners
            except ValueError as exc:
                foot = {"version": 1, "available": False, "reason": str(exc)}
        else:
            foot = {"version": 1, "available": False, "reason": "发送任务时尚未标定球场四角，无法计算跑动指标。"}
        _write_json(local_dir / "footwork.json", foot)

        _status(queue_workdir, "ai_coach", 0.9, job_id=job_id)
        ai = cloud_coach.generate(local_dir, ai_base, ai_key, ai_model)
        _write_json(local_dir / "cloud_coach.json", ai)
        result = {
            "version": 1,
            "protocol": cloud_queue.PROTOCOL_VERSION,
            "job_id": job_id,
            "session_id": job.get("session_id") or job_id,
            "status": "done",
            "completed_at": _now(),
            "worker": {"python": sys.version.split()[0], "platform": sys.platform},
            "footwork": bool(foot.get("available")),
            "ai_coach": bool(ai.get("available")),
            "ai_error": None if ai.get("available") else ai.get("reason"),
        }
        _write_json(local_dir / "cloud_result.json", result)
        _status(queue_workdir, "packaging", 0.96, job_id=job_id)
        _write_result(cloud_root, job_id, local_dir, result)
    finally:
        shutil.rmtree(local_root, ignore_errors=True)
    if not keep_workdir:
        shutil.rmtree(queue_workdir, ignore_errors=True)
    return result


def fail_job(workdir, cloud_root, error):
    workdir, cloud_root = Path(workdir), Path(cloud_root)
    job = _read_json(workdir / "job.json") or {}
    job_id = job.get("job_id") or workdir.name
    detail = {
        "version": 1,
        "job_id": job_id,
        "status": "failed",
        "failed_at": _now(),
        "error": str(error),
    }
    try:
        _write_json(workdir / "error.json", detail)
    except OSError:
        pass
    failed = cloud_root / "failed" / job_id
    if failed.exists():
        shutil.rmtree(failed, ignore_errors=True)
    try:
        _move_dir(workdir, failed)
    except OSError:
        pass
    return detail


def process_once(cloud_root, runner=None, ai_base="", ai_key="", ai_model="", keep_workdir=False):
    workdir = claim_next(cloud_root)
    if workdir is None:
        return None
    try:
        return process_job(
            workdir, cloud_root, runner=runner, ai_base=ai_base,
            ai_key=ai_key, ai_model=ai_model, keep_workdir=keep_workdir,
        )
    except Exception as exc:
        fail_job(workdir, cloud_root, exc)
        return {"status": "failed", "error": str(exc)}


def main():
    parser = argparse.ArgumentParser(description="Tennis Coach cloud queue worker")
    parser.add_argument("--queue-dir", required=True)
    parser.add_argument("--once", action="store_true", help="process at most one queued job then exit")
    parser.add_argument("--idle-seconds", type=float, default=5.0)
    parser.add_argument("--stale-seconds", type=int, default=1800)
    parser.add_argument("--keep-workdir", action="store_true")
    args = parser.parse_args()
    cloud_root = cloud_queue.ensure_layout(args.queue_dir)
    ai_base = os.environ.get("TENNIS_COACH_AI_BASE", "")
    ai_key = os.environ.get("TENNIS_COACH_AI_KEY", "")
    ai_model = os.environ.get("TENNIS_COACH_AI_MODEL", "")
    print(f"Tennis Coach cloud worker listening on {cloud_root}", flush=True)
    while True:
        recovered = recover_stale(cloud_root, args.stale_seconds)
        if recovered:
            print("recovered stale jobs:", ", ".join(recovered), flush=True)
        result = process_once(
            cloud_root, ai_base=ai_base, ai_key=ai_key, ai_model=ai_model,
            keep_workdir=args.keep_workdir,
        )
        if result is not None:
            print(json.dumps(result, ensure_ascii=False), flush=True)
            if args.once:
                return 0 if result.get("status") == "done" else 1
        elif args.once:
            print("no queued jobs", flush=True)
            return 0
        time.sleep(max(0.5, args.idle_seconds))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("worker stopped", flush=True)
