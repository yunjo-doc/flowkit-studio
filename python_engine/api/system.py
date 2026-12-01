"""환경 설정, 저장공간, 미디어 파일 제공, 편집·출력."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from api.common import get_or_404
from config import ENGINE_VERSION, init_paths, load_bootstrap, paths, save_bootstrap
from core import orchestrator
from core.exporter import DEFAULT_OPTIONS, collect_clips
from engines import director_engine
from schemas.models import DataRootIn, ExportIn, SettingsIn
from storage import file_manager as fm
from storage import secrets
from storage.database import db

router = APIRouter(tags=["system"])

DEFAULT_SETTINGS = {
    "max_concurrency": 2, "max_attempts": 3, "default_style": "cinematic", "require_image_approval": True,
    "default_duration": 5, "max_shots_per_scene": 6, "auto_backup": True,
}


@router.get("/health")
def health():
    return {"ok": True, "version": ENGINE_VERSION, "data_root": str(paths().root)}


@router.get("/settings")
def get_settings():
    values = {k: db().get_setting(k, v) for k, v in DEFAULT_SETTINGS.items()}
    return {"values": values, "data_root": str(paths().root),
            "bootstrap_data_root": load_bootstrap().get("data_root"),
            "ffmpeg": shutil.which("ffmpeg"), "ffprobe": shutil.which("ffprobe"),
            "secure_store": secrets.available(), "styles": list(director_engine.presets()["styles"].keys()),
            "presets": {k: director_engine.presets()[k] for k in ("compositions", "camera_moves", "durations")},
            "storage": fm.disk_usage(), "version": ENGINE_VERSION}


@router.put("/settings")
def put_settings(body: SettingsIn):
    for k, v in body.values.items():
        if k in DEFAULT_SETTINGS:
            db().set_setting(k, v)
    return get_settings()


@router.put("/settings/data-root")
def set_data_root(body: DataRootIn):
    """데이터 루트 변경은 다음 실행부터 적용된다 (기존 데이터는 자동 이동하지 않음)."""
    p = Path(body.path)
    if not p.is_absolute():
        raise HTTPException(400, "절대 경로를 입력하세요 (예: D:\\FlowKitStudio)")
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise HTTPException(400, f"폴더를 만들 수 없습니다: {e}") from e
    save_bootstrap({**load_bootstrap(), "data_root": str(p)})
    return {"ok": True, "restart_required": True, "data_root": str(p)}


@router.post("/maintenance/clean-temp")
def clean_temp():
    return {"removed": fm.clean_temp()}


@router.post("/maintenance/backup")
def backup():
    return {"path": str(fm.backup_database())}


# ---------------------------------------------------------------- 미디어
@router.get("/media")
def media(path: str):
    """데이터 루트 내부 파일만 제공한다 (경로 이탈 방지)."""
    p = paths().abs(path)
    if p is None:
        raise HTTPException(404)
    root = paths().root.resolve()
    rp = p.resolve()
    if root not in rp.parents and rp != root:
        raise HTTPException(403, "데이터 폴더 밖의 파일입니다")
    if not rp.is_file():
        raise HTTPException(404, "파일이 없습니다")
    return FileResponse(rp)


@router.post("/open-path")
def open_path(path: str):
    p = paths().abs(path)
    if not p or not p.exists():
        raise HTTPException(404, "경로가 없습니다")
    target = p if p.is_dir() else p.parent
    if hasattr(os, "startfile"):
        os.startfile(str(target))  # noqa: S606
    return {"ok": True}


@router.post("/projects/{project_id}/audio")
async def upload_audio(project_id: str, file: UploadFile = File(...)):
    p = get_or_404("projects", project_id, "프로젝트")
    name = fm.safe_filename(file.filename or "audio.mp3")
    if Path(name).suffix.lower() not in fm.AUDIO_EXT:
        raise HTTPException(400, "MP3/WAV/M4A/AAC/OGG 파일만 등록할 수 있습니다")
    dest = fm.project_dir(p) / "audio" / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as out:
        shutil.copyfileobj(file.file, out)
    fm.register_asset(project_id, dest, "audio")
    return {"path": paths().rel(dest)}


@router.get("/projects/{project_id}/assets")
def assets(project_id: str, kind: str | None = None):
    sql = "SELECT * FROM media_assets WHERE project_id=?" + (" AND kind=?" if kind else "") + " ORDER BY created_at DESC"
    return db().all(sql, (project_id, kind) if kind else (project_id,))


# ---------------------------------------------------------------- 출력
@router.get("/projects/{project_id}/timeline")
def timeline(project_id: str, approved_only: bool = False):
    clips = collect_clips(project_id, approved_only)
    total = sum(float(c["duration"] or 0) for c in clips)
    missing = db().all("SELECT s.id, s.shot_number, c.scene_number FROM shots s JOIN scenes c ON c.id=s.scene_id "
                       "WHERE s.project_id=? AND s.video_path IS NULL ORDER BY c.scene_number, s.shot_number",
                       (project_id,))
    return {"clips": clips, "total_duration": total, "missing": missing, "defaults": DEFAULT_OPTIONS}


@router.post("/projects/{project_id}/export")
def export(project_id: str, body: ExportIn):
    get_or_404("projects", project_id, "프로젝트")
    opts = {**DEFAULT_OPTIONS, **body.options}
    import time
    opts["_requested"] = time.time()  # 같은 설정으로 재출력 가능하도록 매 요청 고유
    try:
        return orchestrator.enqueue("export", project_id, "export", opts, max_attempts=1)
    except orchestrator.PipelineError as e:
        raise HTTPException(e.code, str(e)) from e
