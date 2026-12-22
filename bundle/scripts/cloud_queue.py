"""File-based cloud job queue shared by the local studio and Colab/GPU workers."""

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import uuid
import zipfile


PROTOCOL_VERSION = 1
VIDEO_SUFFIXES = (".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm")
RUNTIME_SCRIPTS = (
    "app_version.py", "analyze_video.py", "image_files.py", "coaching.py",
    "coach_report.py", "footwork.py", "cloud_coach.py", "cloud_queue.py",
    "cloud_worker.py", "gpt_coach.py", "playback.py",
)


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


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _job_id(value):
    value = str(value or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value):
        raise ValueError("任务编号无效。")
    return value


def ensure_layout(cloud_root):
    cloud_root = Path(cloud_root).resolve()
    for name in ("inbox", "working", "outbox", "failed"):
        (cloud_root / name).mkdir(parents=True, exist_ok=True)
    return cloud_root


def video_for(session_dir):
    for path in sorted(Path(session_dir).glob("source.*")):
        if path.suffix.lower() in VIDEO_SUFFIXES and path.is_file():
            return path
    return None


def _copy_if_changed(source, target):
    source, target = Path(source), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and target.stat().st_size == source.stat().st_size:
        if _sha256(target) == _sha256(source):
            return
    temp = target.with_name(target.name + f".{uuid.uuid4().hex}.tmp")
    shutil.copy2(source, temp)
    os.replace(temp, target)


def prepare_runtime(cloud_root, bundle_dir):
    """Place a small portable worker + pose model beside the queue for Colab (manifest-cached)."""
    bundle_dir = Path(bundle_dir).resolve()
    runtime = ensure_layout(cloud_root) / "runtime"
    scripts = runtime / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    manifest_path = runtime / "manifest.json"
    existing_manifest = _read_json(manifest_path, {}) or {}
    existing_files = existing_manifest.get("files") if isinstance(existing_manifest.get("files"), dict) else {}
    new_files = {}

    def sync_file(source, rel_key, target):
        src_hash = _sha256(source)
        src_size = source.stat().st_size
        new_files[rel_key] = {"sha256": src_hash, "size": src_size}
        cached = existing_files.get(rel_key)
        if (
            isinstance(cached, dict)
            and cached.get("sha256") == src_hash
            and target.is_file()
            and target.stat().st_size == src_size
        ):
            return
        _copy_if_changed(source, target)

    for name in RUNTIME_SCRIPTS:
        source = bundle_dir / "scripts" / name
        if not source.is_file():
            raise FileNotFoundError(f"云端运行时缺少脚本：{name}")
        sync_file(source, f"scripts/{name}", scripts / name)
    version_file = bundle_dir / "VERSION"
    if version_file.is_file():
        sync_file(version_file, "VERSION", runtime / "VERSION")
    model = bundle_dir / "assets" / "pose_landmarker_full.task"
    if not model.is_file():
        raise FileNotFoundError("云端运行时缺少姿态模型 pose_landmarker_full.task。")
    sync_file(model, f"assets/{model.name}", runtime / "assets" / model.name)
    requirements = bundle_dir / "requirements-cloud.txt"
    if not requirements.is_file():
        raise FileNotFoundError("云端运行时缺少 requirements-cloud.txt。")
    sync_file(requirements, "requirements-cloud.txt", runtime / "requirements-cloud.txt")
    if new_files != existing_files:
        _write_json(manifest_path, {"protocol": PROTOCOL_VERSION, "files": new_files})
    return runtime


def _court_corners(session_dir):
    calib = _read_json(Path(session_dir) / "court_calibration.json")
    if isinstance(calib, dict) and isinstance(calib.get("corners"), list) and len(calib["corners"]) == 4:
        return calib["corners"]
    rows = _read_json(Path(session_dir) / "court.json", [])
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("corners"), list) and len(row["corners"]) == 4:
                return row["corners"]
    return None


def _job_options(session_dir):
    meta = _read_json(Path(session_dir) / "session_meta.json", {}) or {}
    return {
        "hand": meta.get("hand") if meta.get("hand") in ("auto", "left", "right") else "auto",
        "stroke_hint": meta.get("stroke_hint") if meta.get("stroke_hint") in (
            "auto", "forehand", "backhand", "serve", "random"
        ) else "auto",
        "scene": meta.get("scene") if meta.get("scene") in ("ball_machine", "court") else "",
        "training_date": meta.get("training_date"),
        "roi": meta.get("roi"),
        "start": float(meta.get("start") or 0),
        "end": float(meta.get("end") or 0),
        "max_swings": max(1, min(60, int(meta.get("max_swings") or 24))),
    }


def read_local_job(session_dir):
    return _read_json(Path(session_dir) / "cloud_job.json")


def write_local_job(session_dir, data):
    _write_json(Path(session_dir) / "cloud_job.json", data)


def queue_status(cloud_root, job_id):
    cloud_root = Path(cloud_root)
    job_id = _job_id(job_id)
    outbox = cloud_root / "outbox" / job_id
    result = _read_json(outbox / "result.json")
    if isinstance(result, dict):
        zip_file = outbox / "result.zip"
        expected_size = result.get("zip_size")
        zip_ready = zip_file.is_file() and (
            not isinstance(expected_size, int) or expected_size <= 0 or zip_file.stat().st_size == expected_size
        )
        return {
            "job_id": job_id,
            "status": "done" if zip_ready else "working",
            "stage": "done" if zip_ready else "syncing",
            "progress": 1.0 if zip_ready else 0.98,
            "completed_at": result.get("completed_at"),
            "has_result": zip_ready,
            "footwork": bool(result.get("footwork")),
            "ai_coach": bool(result.get("ai_coach")),
            "error": result.get("ai_error"),
        }
    working = cloud_root / "working" / job_id
    status = _read_json(working / "status.json")
    if isinstance(status, dict):
        return {
            "job_id": job_id,
            "status": "working",
            "stage": status.get("stage") or "working",
            "progress": status.get("progress") or 0.0,
            "updated_at": status.get("updated_at"),
            "error": status.get("error"),
        }
    if (working / "job.json").is_file():
        return {"job_id": job_id, "status": "working", "stage": "claimed", "progress": 0.02}
    if (cloud_root / "inbox" / job_id / "job.json").is_file():
        return {"job_id": job_id, "status": "queued", "stage": "queued", "progress": 0.0}
    failure = _read_json(cloud_root / "failed" / job_id / "error.json")
    if isinstance(failure, dict):
        return {
            "job_id": job_id,
            "status": "failed",
            "stage": "failed",
            "progress": 1.0,
            "error": failure.get("error") or "云端处理失败",
            "failed_at": failure.get("failed_at"),
        }
    return None


def create_job(session_dir, cloud_root, bundle_dir):
    """Queue an existing local session without touching any private server."""
    session_dir = Path(session_dir).resolve()
    job_id = _job_id(session_dir.name)
    cloud_root = ensure_layout(cloud_root)
    runtime = prepare_runtime(cloud_root, bundle_dir)

    existing = queue_status(cloud_root, job_id)
    if existing and existing["status"] == "done":
        raise ValueError("云端已有待导入结果，请先点击「导入云端结果」。")
    if existing and existing["status"] in ("queued", "working"):
        return {**existing, "runtime": str(runtime)}

    source = video_for(session_dir)
    if not source:
        raise ValueError("这条记录没有保存原视频，无法发送到云端。")
    target_root = cloud_root / "inbox" / job_id
    if target_root.exists():
        raise ValueError("云端已有同名任务，请先重试或清理云端任务。")
    options = _job_options(session_dir)
    summary = _read_json(session_dir / "session.json", {}) or {}
    summary = summary.get("summary") if isinstance(summary, dict) else {}
    summary = summary if isinstance(summary, dict) else {}
    if options.get("scene") not in ("ball_machine", "court"):
        options["scene"] = summary.get("scene") if summary.get("scene") in ("ball_machine", "court") else "unspecified"
    job = {
        "version": PROTOCOL_VERSION,
        "job_id": job_id,
        "session_id": job_id,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "video_file": source.name,
        "video_size": source.stat().st_size,
        "video_sha256": _sha256(source),
        "options": options,
        "court_corners": _court_corners(session_dir),
        "video_name": summary.get("video_name") or source.name,
        "training_date": options.get("training_date") or summary.get("training_date"),
        "stroke_hint": options.get("stroke_hint") or summary.get("stroke") or "auto",
        "scene": options.get("scene") or "unspecified",
        "requested": ["pose", "footwork", "ai_coach"],
    }
    staging = cloud_root / "inbox" / f".tmp-{job_id}-{uuid.uuid4().hex}"
    staging.mkdir(parents=True)
    try:
        shutil.copy2(source, staging / source.name)
        _write_json(staging / "job.json", job)
        if target_root.exists():
            raise ValueError("云端任务目录已被占用。")
        os.replace(staging, target_root)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    record = {
        "job_id": job_id,
        "status": "queued",
        "cloud_dir": str(cloud_root),
        "created_at": job["created_at"],
        "video_sha256": job["video_sha256"],
    }
    write_local_job(session_dir, record)
    return {**queue_status(cloud_root, job_id), "runtime": str(runtime)}


def _safe_extract(archive, destination):
    destination = Path(destination).resolve()
    total = 0
    count = 0
    limit = 1024 ** 3
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            name = info.filename.replace("\\", "/")
            if not name or name.endswith("/"):
                continue
            parts = Path(name).parts
            if name.startswith("/") or any(part in ("..", "") for part in parts) or ":" in name:
                raise ValueError("云端结果包含非法路径。")
            if parts[0].startswith("source.") or parts[0] in ("source", ".inbox"):
                continue
            target = (destination / name).resolve()
            try:
                target.relative_to(destination)
            except ValueError as exc:
                raise ValueError("云端结果路径越界。") from exc
            count += 1
            if count > 5000:
                raise ValueError("云端结果包文件过多。")
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with bundle.open(info) as source, open(target, "wb") as stream:
                    while chunk := source.read(1024 * 1024):
                        total += len(chunk)
                        if total > limit:
                            raise ValueError("云端结果包解压后超出大小限制。")
                        stream.write(chunk)
            except zipfile.BadZipFile as exc:
                raise ValueError("云端结果压缩包校验失败。") from exc
    return destination


def _merge_tree(source, target):
    copied = 0
    for path in sorted(Path(source).rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(source)
        if relative.parts and relative.parts[0].startswith("source."):
            continue
        destination = Path(target) / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp = destination.with_name(destination.name + f".{uuid.uuid4().hex}.tmp")
        shutil.copy2(path, temp)
        os.replace(temp, destination)
        copied += 1
    return copied


def _remove_cloud_job(cloud_root, job_id):
    cloud_root = Path(cloud_root).resolve()
    removed = []
    for name in ("inbox", "working", "outbox", "failed"):
        target = (cloud_root / name / job_id).resolve()
        try:
            target.relative_to(cloud_root)
        except ValueError:
            continue
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            removed.append(name)
    return removed


def remove_job(session_dir, cloud_root):
    """Remove every queue copy for one local session after the record is deleted."""
    job_id = _job_id(Path(session_dir).name)
    cloud_root = Path(cloud_root).resolve()
    return _remove_cloud_job(cloud_root, job_id)


def import_result(session_dir, cloud_root):
    session_dir = Path(session_dir).resolve()
    job_id = _job_id(session_dir.name)
    cloud_root = Path(cloud_root).resolve()
    outbox = cloud_root / "outbox" / job_id
    result = _read_json(outbox / "result.json")
    if not isinstance(result, dict) or result.get("status") != "done":
        raise ValueError("云端还没有可导入的完成结果。")
    archive = outbox / "result.zip"
    if not archive.is_file():
        raise ValueError("云端结果压缩包不存在。")
    expected_size = result.get("zip_size")
    if isinstance(expected_size, int) and expected_size > 0 and archive.stat().st_size != expected_size:
        raise ValueError("云端结果压缩包仍在同步，请稍后重试导入。")
    expected_sha = result.get("zip_sha256")
    if isinstance(expected_sha, str) and expected_sha and _sha256(archive) != expected_sha:
        raise ValueError("云端结果压缩包校验不通过，请等待 Drive 同步完成或重新处理。")
    staging = session_dir.parent / f".cloud-import-{job_id}-{uuid.uuid4().hex}"
    staging.mkdir(parents=True)
    try:
        _safe_extract(archive, staging)
        payload = _read_json(staging / "session.json")
        if not isinstance(payload, dict):
            raise ValueError("云端结果缺少 session.json。")
        summary = payload.get("summary") or {}
        if summary.get("id") and summary.get("id") != job_id:
            raise ValueError("云端结果与当前训练记录不匹配。")
        copied = _merge_tree(staging, session_dir)
        if not copied:
            raise ValueError("云端结果为空。")
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    _remove_cloud_job(cloud_root, job_id)
    record = {
        "job_id": job_id,
        "status": "imported",
        "cloud_dir": str(cloud_root),
        "imported_at": datetime.now().isoformat(timespec="seconds"),
        "cloud_completed_at": result.get("completed_at"),
        "files_imported": copied,
        "footwork": bool(result.get("footwork")),
        "ai_coach": bool(result.get("ai_coach")),
    }
    write_local_job(session_dir, record)
    return record


def retry_job(session_dir, cloud_root):
    session_dir = Path(session_dir).resolve()
    job_id = _job_id(session_dir.name)
    cloud_root = ensure_layout(cloud_root)
    failed = cloud_root / "failed" / job_id
    inbox = cloud_root / "inbox" / job_id
    if not (failed / "job.json").is_file():
        raise ValueError("云端没有可重试的失败任务。")
    if inbox.exists():
        raise ValueError("任务已在等待队列中。")
    stale_error = failed / "error.json"
    if stale_error.is_file():
        stale_error.unlink()
    os.replace(failed, inbox)
    record = read_local_job(session_dir) or {"job_id": job_id}
    record.update(status="queued", cloud_dir=str(cloud_root), retried_at=datetime.now().isoformat(timespec="seconds"))
    write_local_job(session_dir, record)
    return queue_status(cloud_root, job_id)


def cloud_state(session_dir, cloud_root=None):
    record = read_local_job(session_dir) or {}
    state = dict(record)
    cloud_root = cloud_root or record.get("cloud_dir")
    if cloud_root:
        try:
            live = queue_status(cloud_root, Path(session_dir).name)
        except ValueError:
            live = None
        if live:
            state.update(live)
            state["cloud_dir"] = str(Path(cloud_root).resolve())
    if "status" not in state:
        state["status"] = "not_sent"
    return state
