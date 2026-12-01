"""프로젝트 폴더 구조·미디어 파일 저장·검증·백업 관리 (asset_manager 역할)."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from config import paths
from storage.database import db, new_id, now

PROJECT_SUBDIRS = [
    "script", "characters/references", "storyboard", "audio", "subtitles", "exports", "metadata",
]

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".webm"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}


def next_project_folder() -> str:
    existing = {p.name for p in paths().projects.iterdir() if p.is_dir()}
    n = 1
    while f"project_{n:03d}" in existing:
        n += 1
    return f"project_{n:03d}"


def project_dir(project: dict) -> Path:
    return paths().projects / project["folder"]


def create_project_tree(folder: str) -> Path:
    root = paths().projects / folder
    for sub in PROJECT_SUBDIRS:
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def write_project_json(project: dict) -> None:
    """project.json 은 DB 없이도 프로젝트를 식별할 수 있게 하는 사본이다."""
    f = project_dir(project) / "project.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({k: project[k] for k in ("id", "name", "description", "aspect_ratio", "created_at")},
                            ensure_ascii=False, indent=2), encoding="utf-8")


def scene_dir(project: dict, scene: dict, kind: str) -> Path:
    d = project_dir(project) / "storyboard" / scene["folder"] / kind
    d.mkdir(parents=True, exist_ok=True)
    return d


def next_version_path(directory: Path, stem: str, ext: str) -> tuple[Path, int]:
    """같은 컷을 재생성해도 이전 결과를 덮어쓰지 않도록 버전 번호를 붙인다."""
    v = 1
    pat = re.compile(rf"^{re.escape(stem)}_v(\d+)\.")
    for f in directory.glob(f"{stem}_v*"):
        m = pat.match(f.name)
        if m:
            v = max(v, int(m.group(1)) + 1)
    return directory / f"{stem}_v{v}{ext}", v


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class FileValidationError(Exception):
    pass


def validate_media(path: Path, kind: str) -> None:
    if not path.exists():
        raise FileValidationError(f"파일이 존재하지 않습니다: {path}")
    size = path.stat().st_size
    if size < 64:
        raise FileValidationError(f"파일 크기가 비정상입니다({size} bytes): {path.name}")
    head = path.read_bytes()[:16]
    if kind == "image":
        ok = head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8") or head[8:12] == b"WEBP"
        if not ok:
            raise FileValidationError(f"이미지 형식이 아닙니다: {path.name}")
    elif kind == "video":
        if b"ftyp" not in head and not head.startswith(b"\x1a\x45\xdf\xa3"):
            raise FileValidationError(f"영상 형식이 아닙니다: {path.name}")


def register_asset(project_id: str, path: Path, kind: str, shot_id: str | None = None,
                   generation_id: str | None = None, version: int | None = None) -> dict:
    data = {
        "id": new_id("m_"), "project_id": project_id, "shot_id": shot_id, "generation_id": generation_id,
        "kind": kind, "path": paths().rel(path), "mime": mimetypes.guess_type(path.name)[0],
        "size": path.stat().st_size, "sha256": sha256_of(path), "version": version, "created_at": now(),
    }
    db().insert("media_assets", data)
    return data


def safe_filename(name: str) -> str:
    name = re.sub(r"[^\w.\-가-힣]+", "_", name).strip("._")
    return name or "file"


def disk_usage() -> dict:
    root = paths().root
    total, used, free = shutil.disk_usage(root.anchor or root)
    return {"root": str(root), "total": total, "used": used, "free": free,
            "data_size": dir_size(root)}


def dir_size(p: Path) -> int:
    s = 0
    for f in p.rglob("*"):
        try:
            if f.is_file():
                s += f.stat().st_size
        except OSError:
            pass
    return s


def clean_temp() -> int:
    removed = 0
    for f in paths().temp.iterdir():
        try:
            if f.is_dir():
                shutil.rmtree(f)
            else:
                f.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def backup_database(keep: int = 10) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = paths().backups / f"flowkit_{stamp}.db"
    out = sqlite3.connect(str(dest))
    try:
        with db()._lock:
            db().conn.backup(out)
    finally:
        out.close()
    backups = sorted(paths().backups.glob("flowkit_*.db"))
    for old in backups[:-keep]:
        old.unlink(missing_ok=True)
    return dest
